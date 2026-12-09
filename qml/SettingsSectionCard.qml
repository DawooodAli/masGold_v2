import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: sectionCard
    property string sectionTitle: ""
    property color accentColor: theme.gold
    property alias content: sectionBody.data
    implicitHeight: sectionLayout.implicitHeight + 28
    color: theme.bgSecondary
    radius: theme.radiusCard
    border.color: theme.cardBorder
    border.width: 1
    ColumnLayout {
        id: sectionLayout
        anchors.fill: parent; anchors.margins: 14; spacing: 10
        GoldPriceLabel {
            Layout.fillWidth: true; visible: sectionCard.sectionTitle.length > 0
            value: sectionCard.sectionTitle; color: sectionCard.accentColor
            font.pixelSize: theme.fontSection; font.bold: true
        }
        ColumnLayout { id: sectionBody; Layout.fillWidth: true; spacing: 10 }
    }
}
