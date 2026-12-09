import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

TextField {
    font.family: "Cairo"
    horizontalAlignment: Text.AlignRight
    verticalAlignment: Text.AlignVCenter
    topPadding: 6; bottomPadding: 6; leftPadding: 10; rightPadding: 10
    topInset: 0; bottomInset: 0
    selectByMouse: true
    placeholderText: text.length ? "" : "\u200f0.00"
    inputMethodHints: Qt.ImhFormattedNumbersOnly
    color: theme.textPrimary
    background: Rectangle {
        color: theme.bgTertiary
        border.color: parent.activeFocus ? theme.gold : theme.border
        radius: theme.radiusSmall
    }
}
