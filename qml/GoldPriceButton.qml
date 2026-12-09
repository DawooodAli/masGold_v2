import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Button {
    id: priceButton
    property bool primaryAction: false
    readonly property bool active: primaryAction || (checkable && checked)   // a chosen toggle looks like the primary button
    implicitHeight: 36
    leftPadding: 12
    rightPadding: 12
    font.family: "Cairo"
    contentItem: GoldPriceLabel {
        value: priceButton.text
        color: !priceButton.enabled ? theme.textMuted : priceButton.active ? theme.bgPrimary : theme.textPrimary
    }
    background: Rectangle {
        color: priceButton.active && priceButton.enabled ? (priceButton.down ? theme.goldDark : theme.gold) : theme.bgTertiary
        border.color: priceButton.active ? theme.goldDark : theme.border
        radius: theme.radiusSmall
    }
}
