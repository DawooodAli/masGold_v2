import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

RowLayout {
    property string caption: ""
    property string value: ""
    property int captionWidth: 95
    spacing: 10
    CustomerLabel {
        Layout.fillWidth: true
        value: parent.value.length ? parent.value : "—"
    }
    CustomerLabel {
        Layout.preferredWidth: parent.captionWidth
        value: parent.caption
        color: theme.textMuted
    }
}
