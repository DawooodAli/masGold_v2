import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Dialog {
    id: settingsDialog
    property string dialogTitle: ""
    default property alias body: dialogBody.data
    modal: true
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(880, root.width - 60)
    height: Math.min(root.height - 60, 760)
    padding: 14
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: Rectangle { color: theme.bgPrimary; radius: theme.radiusCard; border.color: theme.cardBorder; border.width: 1 }
    header: Rectangle {
        implicitHeight: 46; color: "transparent"
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 18; layoutDirection: Qt.RightToLeft
            GoldPriceLabel { Layout.fillWidth: true; value: settingsDialog.dialogTitle; color: theme.gold; font.pixelSize: theme.fontPageTitle; font.bold: true }
            GoldPriceButton { objectName: settingsDialog.objectName + "Close"; text: "✕  إغلاق"; onClicked: settingsDialog.close() }
        }
    }
    contentItem: ScrollView {
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ColumnLayout { id: dialogBody; width: parent.width; spacing: 10 }
    }
}
