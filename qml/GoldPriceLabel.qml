import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Label {
    property string value: ""
    text: "\u200f" + value
    font.family: "Cairo"
    font.pixelSize: theme.fontBody
    color: theme.textPrimary
    horizontalAlignment: Text.AlignRight
    verticalAlignment: Text.AlignVCenter
    wrapMode: Text.WordWrap
}
