import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Button {

        property bool selected: false

        Layout.fillWidth: true
        Layout.preferredHeight: root.sidebarTight ? 30 : root.sidebarCompact ? 34 : root.sidebarShort ? 38 : 40

        flat: true
        hoverEnabled: true


        contentItem: Label {

            text: parent.text

            color:
                parent.selected
                ? theme.goldBright
                : theme.textSecondary

            font.family: "Cairo"
            font.pixelSize: theme.fontSection
            font.bold: parent.selected

            horizontalAlignment: Text.AlignRight
            verticalAlignment: Text.AlignVCenter

            rightPadding: 14
        }


        background: Rectangle {

            radius: theme.radiusSmall

            color:
                parent.selected
                ? theme.bgTertiary
                : parent.hovered
                    ? theme.panelHover
                    : "transparent"

            border.width:
                parent.selected
                ? 1
                : 0

            border.color:
                parent.selected
                ? theme.goldDark
                : "transparent"


            Rectangle {
                visible: parent.parent.selected

                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter

                width: 3
                height: parent.height - 12

                radius: 2

                color: theme.gold
            }
        }
}
