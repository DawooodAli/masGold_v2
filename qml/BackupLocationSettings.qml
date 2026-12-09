import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: backupCard
    objectName: "settingsBackupLocation"
    sectionTitle: "النسخ الاحتياطي التلقائي"
    accentColor: theme.gold
    readonly property var vm: typeof backupLocationVM !== "undefined" ? backupLocationVM : null
    visible: !!vm && vm.canManage
    Component.onCompleted: if (vm && vm.canManage) vm.refresh()
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "فولدر النسخ الاحتياطي اليومي لقاعدة البيانات. يمكن تغييره لأي درايف (مثل D: أو فلاشة أو درايف شبكة). النسخة القادمة المجدولة تُكتب في المكان الجديد، وأي نسخ قديمة تبقى في مكانها."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceLabel { Layout.preferredWidth: 110; value: "الفولدر الحالي"; color: theme.textSecondary }
            GoldPriceInput { id: backupFolder; objectName: "backupFolder"; Layout.fillWidth: true; Layout.preferredHeight: 34
                             text: backupCard.vm ? backupCard.vm.folder : ""; placeholderText: "D:\\masGold_backups" }
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceButton {
                objectName: "backupSave"; text: "حفظ"; enabled: !!backupCard.vm && !backupCard.vm.busy && backupFolder.text.trim().length > 0
                onClicked: backupCard.vm.save(backupFolder.text)
            }
            GoldPriceButton {
                objectName: "backupTest"; text: "اختبار المكان"; enabled: !!backupCard.vm && !backupCard.vm.busy && backupFolder.text.trim().length > 0
                onClicked: backupCard.vm.test(backupFolder.text)
            }
            GoldPriceButton {
                objectName: "backupDefault"; text: "الافتراضي"; enabled: !!backupCard.vm && !backupCard.vm.busy
                onClicked: backupFolder.text = backupCard.vm.defaultFolder
            }
            Item { Layout.fillWidth: true }
        },
        GoldPriceLabel {
            objectName: "backupMessage"; Layout.fillWidth: true; visible: value.length > 0; wrapMode: Text.WordWrap
            value: backupCard.vm ? backupCard.vm.message : ""
            color: backupCard.vm && backupCard.vm.messageIsError ? theme.priceError : theme.green
        }
    ]
}
