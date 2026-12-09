import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: deleteZone

    property bool everUsed: true
    property string buttonName: ""
    property string blockedName: ""

    signal deleteRequested()

    Layout.preferredWidth: 250
    Layout.preferredHeight: 62
    radius: theme.radiusSmall
    color: "transparent"
    border.color: deleteZone.everUsed ? theme.border : theme.red
    border.width: 1

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 6
        spacing: 2

        Label {
            Layout.fillWidth: true
            text: "منطقة الإجراءات الحساسة"
            color: deleteZone.everUsed ? theme.textDisabled : theme.red
            font.family: "Cairo"
            font.pixelSize: theme.fontCaption
            horizontalAlignment: Text.AlignRight
        }

        Label {
            objectName: deleteZone.blockedName
            visible: deleteZone.everUsed
            Layout.fillWidth: true
            text: "لا يمكن الحذف النهائي لأن السجل استُخدم سابقًا."
            color: theme.textMuted
            font.family: "Cairo"
            font.pixelSize: theme.fontCaption
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignRight
        }

        Button {
            id: deleteZoneButton
            objectName: deleteZone.buttonName
            visible: !deleteZone.everUsed
            Layout.fillWidth: true
            Layout.preferredHeight: 28
            flat: true
            text: "🗑  حذف نهائي"
            font.family: "Cairo"
            font.pixelSize: theme.fontTableHeader
            contentItem: Label {
                text: deleteZoneButton.text; color: theme.red; font: deleteZoneButton.font
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            }
            onClicked: deleteZone.deleteRequested()
        }
    }
}
