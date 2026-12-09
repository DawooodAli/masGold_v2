import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Rectangle {
    id: actionMessageBox

    // The Master Data page that owns this box: a message from another page never shows here.
    property string scope: ""

    visible:
        masterDataVM.actionMessage.length > 0
        && masterDataVM.actionScope === scope

    // A success note fades after a few seconds; an error stays while the user is on the page.
    Timer {
        id: actionMessageTimer
        interval: 6000
        onTriggered: if (masterDataVM.actionSuccess && masterDataVM.actionScope === actionMessageBox.scope)
                         masterDataVM.clearAction()
    }
    Connections {
        target: masterDataVM
        function onActionChanged() {
            if (masterDataVM.actionSuccess && masterDataVM.actionScope === actionMessageBox.scope
                    && masterDataVM.actionMessage.length > 0)
                actionMessageTimer.restart()
            else
                actionMessageTimer.stop()
        }
    }

    Layout.fillWidth: true
    Layout.preferredHeight: 46

    radius: theme.radiusSmall

    color:
        masterDataVM.actionSuccess
        ? "#16271F"
        : theme.redBackground

    border.color:
        masterDataVM.actionSuccess
        ? theme.green
        : theme.red

    border.width: 1


    Label {
        anchors.fill: parent
        anchors.margins: 10

        text:
            masterDataVM.actionMessage

        color:
            masterDataVM.actionSuccess
            ? theme.green
            : theme.red

        font.family: "Cairo"
        font.pixelSize: theme.fontBody

        horizontalAlignment: Text.AlignRight
        verticalAlignment: Text.AlignVCenter
    }
}
