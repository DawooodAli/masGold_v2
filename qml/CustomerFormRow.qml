import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

RowLayout {
    property string caption: ""
    property alias text: customerFormField.text
    property alias maximumLength: customerFormField.maximumLength
    spacing: 12
    CustomerField {
        id: customerFormField
        Layout.fillWidth: true
    }
    CustomerLabel {
        Layout.preferredWidth: 100
        value: parent.caption
        color: theme.textSecondary
    }
}
