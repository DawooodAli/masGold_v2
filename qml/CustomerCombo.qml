import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ComboBox {
    id: customerCombo
    font.family: "Cairo"
    textRole: "label"
    valueRole: "value"
    implicitHeight: 40
    leftPadding: 28
    rightPadding: 10
    contentItem: CustomerLabel {
        value: customerCombo.displayText
        elide: Text.ElideLeft
        wrapMode: Text.NoWrap
    }
    delegate: ItemDelegate {
        width: customerCombo.width
        highlighted: customerCombo.highlightedIndex === index
        font.family: "Cairo"
        contentItem: CustomerLabel {
            value: String(modelData[customerCombo.textRole] || "")
        }
    }
    indicator: CustomerLabel {
        x: 10
        y: (customerCombo.height - height) / 2
        value: "▾"
        color: theme.gold
    }
    background: Rectangle {
        radius: theme.radiusSmall
        color: theme.bgPrimary
        border.color: customerCombo.activeFocus ? theme.gold : theme.border
    }
}
