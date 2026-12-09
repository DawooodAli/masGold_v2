import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

GridLayout {
    id: priceGrid
    property var priceRows: []
    readonly property string derivedText: {
        for (var i = 0; i < priceRows.length; ++i)
            if (priceRows[i].derived === true) return "عيار " + priceRows[i].karat + ": " + priceRows[i].derived_note
        return ""
    }
    columns: 3
    columnSpacing: 18
    rowSpacing: 5
    layoutDirection: Qt.RightToLeft
    GoldPriceLabel { Layout.preferredWidth: 72; value: "العيار"; color: theme.gold }
    GoldPriceLabel { Layout.fillWidth: true; value: "شراء المحل"; color: theme.priceBuy }
    GoldPriceLabel { Layout.fillWidth: true; value: "بيع المحل"; color: theme.priceSell }
    // 22K is never quoted by the provider: its prices are derived from the approved 24K quote and are labelled as such.
    GoldPriceLabel {
        objectName: priceGrid.objectName + "-derivedNote"
        Layout.columnSpan: 3
        Layout.fillWidth: true
        visible: priceGrid.derivedText !== ""
        value: priceGrid.derivedText
        color: theme.textMuted
        font.pixelSize: theme.fontBody
        wrapMode: Text.WordWrap
    }
    Repeater {
        model: priceGrid.priceRows.length * 3
        delegate: GoldPriceLabel {
            required property int index
            readonly property int column: index % 3
            readonly property var row: priceGrid.priceRows[Math.floor(index / 3)]
            objectName: priceGrid.objectName + "-" + column + "-" + row.karat
            Layout.fillWidth: column !== 0
            Layout.preferredWidth: column === 0 ? 72 : 145
            value: column === 0 ? "عيار " + row.karat
                   : "\u2066" + (column === 1 ? row.shop_buy_price_per_gram : row.shop_sell_price_per_gram) + "\u2069"
            wrapMode: Text.NoWrap
            font.bold: column === 0
            color: column === 1 ? theme.priceBuy : column === 2 ? theme.priceSell : theme.textSecondary
        }
    }
}
