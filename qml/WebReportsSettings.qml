import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: webCard
    objectName: "settingsWebReports"
    sectionTitle: "تقارير الأيباد"
    accentColor: theme.priceBuy
    readonly property var vm: typeof webReportsVM !== "undefined" ? webReportsVM : null
    visible: !!vm && vm.canManage
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "التقارير على الأيباد (عرض فقط) تشتغل تلقائيًا مع البرنامج. افتح العنوان التالي من Safari على الأيباد (Tailscale شغال على الكمبيوتر والأيباد بنفس الحساب) ثم «إضافة للشاشة الرئيسية». الدخول بنفس حساب البرنامج."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        GoldPriceLabel {
            objectName: "webReportsStatus"; Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: webCard.vm ? "الحالة: " + webCard.vm.status : ""
            color: webCard.vm && webCard.vm.running ? theme.green : theme.textSecondary
        },
        Repeater {
            model: webCard.vm ? webCard.vm.addresses : []
            delegate: RowLayout {
                required property string modelData
                required property int index
                Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
                GoldPriceLabel { Layout.preferredWidth: 110; value: index === 0 ? "العنوان الثابت" : "عنوان بديل"; color: theme.textSecondary }
                GoldPriceInput { objectName: "webReportsAddress_" + index; Layout.fillWidth: true; Layout.preferredHeight: 34; readOnly: true; text: modelData }
                GoldPriceButton { objectName: "webReportsCopy_" + index; text: "نسخ"; onClicked: webCard.vm.copy(modelData) }
            }
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceButton {
                objectName: "webReportsHttps"; text: "تفعيل HTTPS"; visible: !!webCard.vm && webCard.vm.running && !webCard.vm.httpsActive
                onClicked: webCard.vm.enableHttps()
            }
            GoldPriceLabel { objectName: "webReportsHttpsMessage"; Layout.fillWidth: true; visible: !!webCard.vm && webCard.vm.httpsMessage.length > 0; wrapMode: Text.WordWrap
                             value: webCard.vm ? webCard.vm.httpsMessage : ""; color: theme.textSecondary; font.pixelSize: theme.fontTableHeader }
            GoldPriceButton {
                objectName: "webReportsToggle"; text: webCard.vm && webCard.vm.enabled ? "إيقاف التشغيل التلقائي" : "تشغيل"
                enabled: !!webCard.vm
                onClicked: webCard.vm.setEnabled(!webCard.vm.enabled)
            }
            Item { Layout.fillWidth: true }
        },
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "لو الأيباد ما فتحش العنوان: تأكد إن Tailscale شغال على الاتنين، وإن Windows Firewall يسمح للبرنامج بالاتصالات الواردة على شبكة Tailscale. الخادم لا يستمع إلا على هذا الكمبيوتر وشبكة Tailscale الخاصة بك."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        }
    ]
}
