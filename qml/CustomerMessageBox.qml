import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

CustomerCard {
    property string message: ""
    property bool success: false
    Layout.fillWidth: true
    implicitHeight: customerMessage.implicitHeight + 20
    visible: message.length > 0
    border.color: success ? theme.green : theme.red
    CustomerLabel {
        id: customerMessage
        anchors.fill: parent
        anchors.margins: 10
        value: parent.message
        color: parent.success ? theme.green : theme.red
    }
}
