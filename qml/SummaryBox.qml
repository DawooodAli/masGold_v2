import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: summaryBox

    property string title: ""
    property string value: ""

    property color accentColor:
        theme.gold


    Layout.fillWidth: true
    Layout.preferredHeight: 76

    color: theme.bgSecondary

    radius: theme.radiusCard

    border.color: theme.border
    border.width: 1


    RowLayout {
        anchors.fill: parent

        anchors.leftMargin: 16
        anchors.rightMargin: 16


        Label {
            text: summaryBox.title

            color: theme.textMuted

            font.family: "Cairo"
            font.pixelSize: theme.fontBody
        }


        Item {
            Layout.fillWidth: true
        }


        Label {
            text: summaryBox.value

            color: summaryBox.accentColor

            font.family: "Cairo"
            font.pixelSize: theme.fontNumber
            font.bold: true
        }
    }
}
