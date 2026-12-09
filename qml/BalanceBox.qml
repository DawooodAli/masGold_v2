import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: box
    property color accent: theme.gold
    property string caption: ""
    property string karat: ""
    property string valueName: ""
    property string value: ""
    property bool zero: false
    Layout.preferredHeight: root.sidebarTight ? 32 : root.sidebarCompact ? 34 : root.sidebarShort ? 38 : 40               // one line: «كسر 21» on the right, the figure on the left
    Layout.fillWidth: true
    Layout.preferredWidth: 1
    Layout.minimumWidth: boxRow.implicitWidth + 16
    radius: theme.radiusSmall
    color: theme.bgTertiary
    border.color: balanceStrip.failed ? theme.red : theme.border
    border.width: 1
    RowLayout {
        id: boxRow
        anchors.fill: parent
        anchors.leftMargin: 10
        anchors.rightMargin: 10
        layoutDirection: Qt.RightToLeft
        spacing: 4
        Label {
            text: box.caption
            color: theme.textMuted
            font.family: "Cairo"
            font.pixelSize: balanceStrip.labelSize
        }
        Label {
            id: karatLabel
            visible: box.karat.length > 0
            text: box.karat
            color: box.accent
            opacity: box.zero ? 0.6 : 1
            font.family: "Cairo"
            font.pixelSize: balanceStrip.karatSize
            font.bold: true
        }
        Item { Layout.fillWidth: true }
        Label {
            objectName: box.valueName
            text: box.value
            color: box.karat.length ? theme.textPrimary : box.accent        // cash: the gold figure
            opacity: box.zero ? 0.45 : 1
            font.family: "Cairo"
            font.pixelSize: balanceStrip.valueSize
            font.bold: true
        }
    }
}
