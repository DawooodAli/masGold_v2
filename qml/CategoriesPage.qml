import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: categoriesPage

    property string pageTitle: ""
    property bool showDisabled: false


    Rectangle {
        anchors.fill: parent
        color: theme.bgPrimary
    }


    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14


        // ------------------------------------------------
        // HEADER
        // ------------------------------------------------

        RowLayout {
            Layout.fillWidth: true


            ColumnLayout {
                spacing: 2


                Label {
                    text: "🏷️ إدارة الفئات"

                    Layout.fillWidth: true

                    color: theme.gold

                    font.family: "Cairo"
                    font.pixelSize: theme.fontPageTitle
                    font.bold: true

                    horizontalAlignment:
                        Text.AlignRight
                }


                Label {
                    text:
                        "قواعد المصنعية وحدود موافقة المدير"

                    Layout.fillWidth: true

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody

                    horizontalAlignment:
                        Text.AlignRight
                }
            }


            Item {
                Layout.fillWidth: true
            }


            Button {
                text: "↻  تحديث"

                font.family: "Cairo"

                onClicked:
                    masterDataVM.refresh()
            }


            Button {
                text: "←  العودة للإعدادات"

                font.family: "Cairo"

                onClicked:
                    root.currentPage = 6
            }
        }


        // ------------------------------------------------
        // SUMMARY
        // ------------------------------------------------

        RowLayout {
            Layout.fillWidth: true
            spacing: 10


            SummaryBox {
                title: "الفئات النشطة"

                value:
                    masterDataVM.categoryCount.toString()

                accentColor:
                    theme.green
            }


            SummaryBox {
                title: "الفئات المعطلة"

                value:
                    masterDataVM.disabledCategoryCount.toString()

                accentColor:
                    theme.red
            }


            SummaryBox {
                title: "إجمالي الفئات"

                value:
                    masterDataVM.allCategoryCount.toString()

                accentColor:
                    theme.gold
            }
        }


        // ------------------------------------------------
        // TOOLBAR
        // ------------------------------------------------

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 62

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            RowLayout {
                anchors.fill: parent

                anchors.leftMargin: 12
                anchors.rightMargin: 12

                spacing: 8


                Button {
                    text:
                        "✓  النشطة  "
                        + masterDataVM.categoryCount

                    checkable: true

                    checked:
                        !categoriesPage.showDisabled

                    onClicked:
                        categoriesPage.showDisabled = false
                }


                Button {
                    text:
                        "⛔  المعطلة  "
                        + masterDataVM.disabledCategoryCount

                    checkable: true

                    checked:
                        categoriesPage.showDisabled

                    onClicked:
                        categoriesPage.showDisabled = true
                }


                Item {
                    Layout.fillWidth: true
                }


                Button {
                    objectName: "newCategoryButton"
                    text: "＋  فئة جديدة"

                    font.family: "Cairo"
                    font.bold: true

                    onClicked:
                        editCategoryDialog.openNew()
                }
            }
        }


        ActionMessageBox { scope: "categories"; objectName: "categoriesMessage" }


        // ------------------------------------------------
        // CATEGORY LIST
        // ------------------------------------------------

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            ColumnLayout {
                visible:
                    categoriesPage.showDisabled
                    && masterDataVM.disabledCategoryCount === 0

                anchors.centerIn: parent

                spacing: 8


                Label {
                    text: "✓"

                    color: theme.green

                    font.pixelSize: 38

                    Layout.alignment:
                        Qt.AlignHCenter
                }


                Label {
                    text:
                        "لا توجد فئات معطلة"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontSection

                    Layout.alignment:
                        Qt.AlignHCenter
                }
            }


            ListView {
                id: categoriesList

                visible:
                    categoriesPage.showDisabled
                    ? masterDataVM.disabledCategoryCount > 0
                    : masterDataVM.categoryCount > 0

                anchors.fill: parent
                anchors.margins: 12

                clip: true
                spacing: 8

                model:
                    categoriesPage.showDisabled
                    ? masterDataVM.inactiveCategories
                    : masterDataVM.categories


                delegate: Rectangle {

                    required property var modelData

                    width:
                        categoriesList.width

                    height: 112

                    radius:
                        theme.radiusSmall

                    color:
                        categoryMouse.containsMouse
                        && !categoriesPage.showDisabled
                        ? theme.panelHover
                        : theme.bgTertiary

                    border.color:
                        categoriesPage.showDisabled
                        ? theme.red
                        : theme.border

                    border.width: 1


                    RowLayout {
                        anchors.fill: parent

                        anchors.leftMargin: 16
                        anchors.rightMargin: 16

                        spacing: 16


                        // Category code circle
                        Rectangle {
                            Layout.preferredWidth: 58
                            Layout.preferredHeight: 58

                            radius: 29

                            color: theme.bgSecondary

                            border.color:
                                categoriesPage.showDisabled
                                ? theme.red
                                : theme.gold

                            border.width: 2


                            Label {
                                anchors.centerIn: parent

                                text:
                                    modelData.code
                                    ? modelData.code
                                    : "—"

                                color:
                                    categoriesPage.showDisabled
                                    ? theme.textMuted
                                    : theme.gold

                                font.family: "Cairo"
                                font.pixelSize: theme.fontPageTitle
                                font.bold: true
                            }
                        }


                        ColumnLayout {
                            Layout.fillWidth: true

                            spacing: 3


                            Label {
                                Layout.fillWidth: true

                                text:
                                    modelData.name
                                    ? modelData.name
                                    : "الفئة "
                                      + modelData.code

                                color:
                                    categoriesPage.showDisabled
                                    ? theme.textMuted
                                    : theme.textPrimary

                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                                font.bold: true

                                horizontalAlignment:
                                    Text.AlignRight
                            }


                            Label {
                                Layout.fillWidth: true

                                text:
                                    "مصنعية الشراء: "
                                    + (
                                        modelData.purchase_making_min_per_gram
                                        !== null
                                        && modelData.purchase_making_min_per_gram
                                        !== undefined

                                        ? modelData.purchase_making_min_per_gram

                                        : "—"
                                    )
                                    + "  ←  "
                                    + (
                                        modelData.purchase_making_max_per_gram
                                        !== null
                                        && modelData.purchase_making_max_per_gram
                                        !== undefined

                                        ? modelData.purchase_making_max_per_gram

                                        : "—"
                                    )

                                color:
                                    theme.textMuted

                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader

                                horizontalAlignment:
                                    Text.AlignRight
                            }


                            Label {
                                Layout.fillWidth: true
                                visible: false                                      // owner 2026-11-12: the sale-making range is no longer used

                                text:
                                    "مصنعية البيع: "
                                    + (
                                        modelData.sale_making_min_per_gram
                                        !== null
                                        && modelData.sale_making_min_per_gram
                                        !== undefined

                                        ? modelData.sale_making_min_per_gram

                                        : "—"
                                    )
                                    + "  ←  "
                                    + (
                                        modelData.sale_making_max_per_gram
                                        !== null
                                        && modelData.sale_making_max_per_gram
                                        !== undefined

                                        ? modelData.sale_making_max_per_gram

                                        : "—"
                                    )

                                color:
                                    theme.textMuted

                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader

                                horizontalAlignment:
                                    Text.AlignRight
                            }


                            Label {
                                Layout.fillWidth: true
                                visible: false                                      // owner 2026-11-12: the manager-approval limit is set in «تكلفة المصنعية للحروف»

                                text:
                                    modelData.manager_approval_below_per_gram
                                    !== null
                                    && modelData.manager_approval_below_per_gram
                                    !== undefined

                                    ? "⚠ موافقة المدير أقل من: "
                                      + modelData.manager_approval_below_per_gram
                                      + " ج/جرام"

                                    : "لا يوجد حد موافقة مدير"

                                color:
                                    modelData.manager_approval_below_per_gram
                                    !== null
                                    && modelData.manager_approval_below_per_gram
                                    !== undefined

                                    ? theme.amber
                                    : theme.textDisabled

                                font.family: "Cairo"
                                font.pixelSize: theme.fontCaption

                                horizontalAlignment:
                                    Text.AlignRight
                            }
                        }


                        Button {
                            visible:
                                categoriesPage.showDisabled

                            text:
                                "↻  إعادة تفعيل"

                            font.family:
                                "Cairo"

                            onClicked: {

                                reactivateCategoryDialog.categoryId =
                                    Number(modelData.id)

                                reactivateCategoryDialog.categoryCode =
                                    modelData.code || ""

                                reactivateCategoryDialog.open()
                            }
                        }

                            Button {
                                objectName: "deleteDisabledCategory"
                                id: deleteDisabledCategory
                                visible: categoriesPage.showDisabled
                                flat: true
                                text: "🗑  حذف نهائي"
                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader
                                contentItem: Label {
                                    text: deleteDisabledCategory.text; color: theme.red; font: deleteDisabledCategory.font
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                }
                                onClicked: deleteMasterDialog.ask("category", Number(modelData.id), modelData.code || "")
                            }


                        Label {
                            visible:
                                !categoriesPage.showDisabled

                            text: "تعديل  ›"

                            color: theme.gold

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader
                        }
                    }


                    MouseArea {
                        id: categoryMouse

                        anchors.fill: parent

                        enabled:
                            !categoriesPage.showDisabled

                        hoverEnabled: true

                        cursorShape:
                            enabled
                            ? Qt.PointingHandCursor
                            : Qt.ArrowCursor

                        onClicked:
                            editCategoryDialog.openCategory(
                                modelData
                            )
                    }
                }
            }
        }
    }
}
