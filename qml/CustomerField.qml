import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

TextField {
    font.family: "Cairo"
    horizontalAlignment: Text.AlignRight
    selectByMouse: true
    color: theme.textPrimary
    placeholderTextColor: theme.textMuted
    implicitHeight: 40
    leftPadding: 10
    rightPadding: 10
    background: Rectangle {
        radius: theme.radiusSmall
        color: theme.bgPrimary
        border.color: parent.activeFocus ? theme.gold : theme.border
    }
}
