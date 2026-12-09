import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: settingsCardRoot

    signal clicked()

    property string title: ""
    property string value: ""
    property string subtitle: ""

    property color accentColor:
        theme.gold

    property bool clickable: false


    Layout.fillWidth: true
    Layout.preferredHeight: 125


    color:
        cardMouse.containsMouse
        && clickable
        ? theme.panelHover
        : theme.bgSecondary

    radius: theme.radiusCard

    border.color:
        cardMouse.containsMouse
        && clickable
        ? accentColor
        : theme.cardBorder

    border.width: 1




    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 3


        RowLayout {
            Layout.fillWidth: true
            layoutDirection: Qt.RightToLeft
            GoldPriceLabel { Layout.fillWidth: true; value: settingsCardRoot.title; color: theme.textMuted }
            GoldPriceLabel { value: settingsCardRoot.value; color: settingsCardRoot.accentColor; font.pixelSize: theme.fontNumber; font.bold: true }
        }
        GoldPriceLabel {
            objectName: settingsCardRoot.objectName + "Subtitle"
            value: settingsCardRoot.subtitle; color: theme.textSecondary
            font.pixelSize: theme.fontTableHeader; Layout.fillWidth: true
            wrapMode: Text.NoWrap; elide: Text.ElideLeft
        }
    }


    MouseArea {
        id: cardMouse

        anchors.fill: parent

        enabled:
            settingsCardRoot.clickable

        hoverEnabled: true

        cursorShape:
            settingsCardRoot.clickable
            ? Qt.PointingHandCursor
            : Qt.ArrowCursor

        onClicked:
            settingsCardRoot.clicked()
    }
}
