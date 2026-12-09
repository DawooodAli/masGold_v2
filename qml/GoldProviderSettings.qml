import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    property alias resultCard: testResultCard
    id: providerPanel
    objectName: "goldProviderSettings"
    property var vm: typeof goldSettingsVM !== "undefined" ? goldSettingsVM : null
    sectionTitle: "إعدادات مصدر أسعار الذهب"
    onVisibleChanged: {
        providerKey.clear(); providerKey2.clear(); providerKey3.clear()
        if (visible && vm && vm.canManage) vm.load()
    }
    Component.onCompleted: { if (visible && vm && vm.canManage) vm.load() }
    Connections {
        target: providerPanel.vm
        function onClearSecret() { providerKey.clear(); providerKey2.clear(); providerKey3.clear() }
        function onLoaded() {
            providerUrl.text = providerPanel.vm.data.base_url || "https://goldtimo.com/api/v1"
            providerTimeout.text = providerPanel.vm.data.timeout || "10"
            providerRefresh.text = providerPanel.vm.data.refresh || "60"
            providerStale.text = providerPanel.vm.data.stale || "300"
        }
    }
    content: [
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 12
            GoldPriceLabel { value: "حالة المفتاح"; color: theme.textMuted }
            GoldPriceLabel {
                objectName: "providerKeyStatus"; Layout.fillWidth: true
                value: !providerPanel.vm || !providerPanel.vm.canManage ? "يتطلب صلاحية الإدارة" :
                    providerPanel.vm.data.stored_count > 1 ? ("محفوظ " + providerPanel.vm.data.stored_count + " مفاتيح API (تُجرَّب بالتناوب)") :
                    providerPanel.vm.data.stored ? "مفتاح API محفوظ" :
                    providerPanel.vm.data.configured ? "مُعد من بيئة التطوير" : "لم يُحفظ مفتاح API"
                color: providerPanel.vm && providerPanel.vm.data.stored ? theme.green : theme.textSecondary
            }
        },
        GridLayout {
            id: providerFields
            objectName: "providerFields"
            columns: providerPanel.width >= 760 ? 4 : 2
            layoutDirection: Qt.RightToLeft
            Layout.fillWidth: true; Layout.maximumWidth: Number.POSITIVE_INFINITY
            Layout.alignment: Qt.AlignRight; columnSpacing: 12; rowSpacing: 4
            enabled: providerPanel.vm && providerPanel.vm.canManage && !providerPanel.vm.busy
            GoldPriceLabel { Layout.preferredWidth: 112; value: "المصدر التلقائي" }
            ComboBox {
                objectName: "providerSource"; Layout.fillWidth: true; Layout.maximumWidth: 300
                Layout.preferredHeight: 34; model: ["GoldTimo"]; font.family: "Cairo"
                contentItem: GoldPriceLabel { value: "GoldTimo"; rightPadding: 28 }
                background: Rectangle { color: theme.bgTertiary; radius: theme.radiusSmall; border.color: theme.border }
            }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "رابط الخدمة" }
            GoldPriceInput {
                id: providerUrl; objectName: "providerUrl"; Layout.fillWidth: true
                Layout.maximumWidth: 300; Layout.preferredHeight: 34
                font.pixelSize: theme.fontTableHeader; inputMethodHints: Qt.ImhUrlCharactersOnly
                text: "https://goldtimo.com/api/v1"
            }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "مهلة الاتصال / ث" }
            GoldPriceInput { id: providerTimeout; objectName: "providerTimeout"; Layout.fillWidth: true; Layout.maximumWidth: 300; Layout.preferredHeight: 34; text: "10" }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "فترة التحديث / ث" }
            GoldPriceInput { id: providerRefresh; objectName: "providerRefresh"; Layout.fillWidth: true; Layout.maximumWidth: 300; Layout.preferredHeight: 34; text: "60" }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "حد قِدم السعر / ث" }
            GoldPriceInput { id: providerStale; objectName: "providerStale"; Layout.fillWidth: true; Layout.maximumWidth: 300; Layout.preferredHeight: 34; text: "300" }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "مفتاح API" }
            GoldPriceInput {
                id: providerKey; objectName: "providerApiKey"; Layout.fillWidth: true
                Layout.maximumWidth: 300; Layout.preferredHeight: 34
                echoMode: TextInput.Password
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                placeholderText: text.length ? "" : "أدخل مفتاحاً جديداً لتغييره"
            }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "مفتاح API الثاني" }
            GoldPriceInput {
                id: providerKey2; objectName: "providerApiKey2"; Layout.fillWidth: true
                Layout.maximumWidth: 300; Layout.preferredHeight: 34
                echoMode: TextInput.Password
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                placeholderText: text.length ? "" : (providerPanel.vm && providerPanel.vm.data.stored_slots && providerPanel.vm.data.stored_slots[1] ? "محفوظ — أدخل مفتاحاً لتغييره" : "اختياري")
            }
            GoldPriceLabel { Layout.preferredWidth: 112; value: "مفتاح API الثالث" }
            GoldPriceInput {
                id: providerKey3; objectName: "providerApiKey3"; Layout.fillWidth: true
                Layout.maximumWidth: 300; Layout.preferredHeight: 34
                echoMode: TextInput.Password
                inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                placeholderText: text.length ? "" : (providerPanel.vm && providerPanel.vm.data.stored_slots && providerPanel.vm.data.stored_slots[2] ? "محفوظ — أدخل مفتاحاً لتغييره" : "اختياري")
            }
        },
        GoldPriceLabel {
            Layout.fillWidth: true; font.pixelSize: theme.fontTableHeader; color: theme.textMuted
            value: "عند حفظ أكثر من مفتاح يتناوب عليها البرنامج ويستعمل التالي إذا رُفض أحدها. الاختبار يجرّب كل مفتاح ولا يعتمد أسعاراً."
        },
        Flow {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            enabled: providerPanel.vm && providerPanel.vm.canManage && !providerPanel.vm.busy
            GoldPriceButton {
                objectName: "testProviderConnection"; text: "اختبار الاتصال"
                onClicked: providerPanel.vm.test(providerUrl.text, providerTimeout.text, providerKey.text, providerKey2.text, providerKey3.text)
            }
            GoldPriceButton {
                objectName: "saveProviderSettings"; text: "حفظ الإعدادات"; primaryAction: true
                onClicked: providerPanel.vm.save(providerUrl.text, providerTimeout.text, providerRefresh.text, providerStale.text, providerKey.text, providerKey2.text, providerKey3.text)
            }
            GoldPriceButton { objectName: "deleteProviderKey"; text: "حذف مفاتيح API"; onClicked: providerPanel.vm.delete() }
        },
        GoldPriceLabel {
            Layout.fillWidth: true; visible: value.length > 0
            value: providerPanel.vm && providerPanel.vm.busy ? "جارٍ تنفيذ العملية…" : ""
            color: theme.textMuted
        },
        GoldPriceLabel {
            objectName: "providerFeedback"; Layout.fillWidth: true
            visible: value.length > 0 && !(providerPanel.vm && providerPanel.vm.result.source)
            value: providerPanel.vm ? providerPanel.vm.message : ""
            color: providerPanel.vm && providerPanel.vm.isError ? theme.priceError : theme.green
        },
        SettingsSectionCard {
            id: testResultCard
            objectName: "providerTestResult"; Layout.fillWidth: true
            readonly property var testResult: providerPanel.vm ? providerPanel.vm.result : ({})
            visible: !!testResult.source
            sectionTitle: testResult.title_text || ""
            accentColor: testResult.passed === false ? theme.priceError : theme.green
            color: theme.bgTertiary
            content: [
                GoldPriceLabel {
                    objectName: "providerTestError"; Layout.fillWidth: true
                    visible: value.length > 0; color: theme.priceError
                    value: testResultCard.testResult.passed === false ? (testResultCard.testResult.error || "") : ""
                },
                GoldPriceLabel { Layout.fillWidth: true; value: "GoldTimo"; color: theme.textSecondary },
                GoldPriceGrid {
                    objectName: "providerTestPrices"; Layout.fillWidth: true
                    Layout.maximumWidth: 460; Layout.alignment: Qt.AlignRight
                    priceRows: testResultCard.testResult.display_prices || []
                },
                GoldPriceLabel {
                    objectName: "providerTestTimestamp"; Layout.fillWidth: true; font.pixelSize: theme.fontTableHeader; color: theme.textMuted
                    value: "آخر تحديث: " + (testResultCard.testResult.provider_time_text || "—")
                },
                GoldPriceLabel {
                    objectName: "providerTestSkew"; Layout.fillWidth: true; font.pixelSize: theme.fontTableHeader
                    color: testResultCard.testResult.passed === false ? theme.priceWarning : theme.textMuted
                    value: "فرق التوقيت بين الأسعار: " + (testResultCard.testResult.skew_text || "—") + " ثانية"
                },
                GoldPriceLabel {
                    objectName: "providerTestCredential"; Layout.fillWidth: true; font.pixelSize: theme.fontTableHeader; color: theme.textMuted
                    value: "مصدر المفتاح: " + (testResultCard.testResult.credential_source_text || "—")
                },
                GoldPriceLabel {
                    objectName: "providerTestKeys"; Layout.fillWidth: true; font.pixelSize: theme.fontTableHeader; color: theme.textMuted
                    visible: value.length > 0
                    value: testResultCard.testResult.keys_text || ""
                }
            ]
        }
    ]
}
