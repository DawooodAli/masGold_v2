import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Button {
    id: customerButton
    font.family: "Cairo"
    implicitHeight: 38
    leftPadding: 12
    rightPadding: 12
    contentItem: CustomerLabel {
        value: customerButton.text
        color: customerButton.enabled ? theme.textPrimary : theme.textDisabled
    }
    background: Rectangle {
        radius: theme.radiusSmall
        color: customerButton.down || customerButton.checked
               ? theme.goldDark : customerButton.hovered ? theme.panelHover : theme.bgTertiary
        border.color: customerButton.checked ? theme.gold : theme.border
    }
}
