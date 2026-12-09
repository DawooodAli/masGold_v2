import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: itemTypesPage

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


        RowLayout {
            Layout.fillWidth: true


            ColumnLayout {
                spacing: 2


                Label {
                    text: "💍 إدارة الأصناف"

                    color: theme.gold

                    font.family: "Cairo"
                    font.pixelSize: theme.fontPageTitle
                    font.bold: true
                }


                Label {
                    text:
                        "إدارة أنواع المشغولات والفئة الافتراضية لكل صنف"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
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


        RowLayout {
            Layout.fillWidth: true
            spacing: 10


            SummaryBox {
                title: "الأصناف النشطة"
                value: masterDataVM.itemTypeCount.toString()
                accentColor: theme.green
            }


            SummaryBox {
                title: "الأصناف المعطلة"
                value: masterDataVM.disabledItemTypeCount.toString()
                accentColor: theme.red
            }


            SummaryBox {
                title: "إجمالي الأصناف"
                value: masterDataVM.allItemTypeCount.toString()
                accentColor: theme.blue
            }
        }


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
                        + masterDataVM.itemTypeCount

                    checkable: true
                    checked: !itemTypesPage.showDisabled

                    onClicked:
                        itemTypesPage.showDisabled = false
                }


                Button {
                    text:
                        "⛔  المعطلة  "
                        + masterDataVM.disabledItemTypeCount

                    checkable: true
                    checked: itemTypesPage.showDisabled

                    onClicked:
                        itemTypesPage.showDisabled = true
                }


                Item {
                    Layout.fillWidth: true
                }


                Button {
                    text: "＋  صنف جديد"

                    font.family: "Cairo"
                    font.bold: true

                    onClicked: {

                        root.rebuildCategoryChoiceModel()

                        newItemTypeNameField.text = ""
                        newItemTypeCodeField.text = ""
                        newItemTypeNotesField.text = ""

                        newItemTypeCategory.currentIndex = 0

                        newItemTypeError.text = ""

                        newItemTypeDialog.open()

                        newItemTypeNameField
                            .forceActiveFocus()
                    }
                }
            }
        }


        ActionMessageBox { scope: "itemTypes"; objectName: "itemTypesMessage" }


        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            ColumnLayout {
                visible:
                    itemTypesPage.showDisabled
                    ? masterDataVM.disabledItemTypeCount === 0
                    : masterDataVM.itemTypeCount === 0

                anchors.centerIn: parent
                spacing: 8


                Label {
                    text:
                        itemTypesPage.showDisabled
                        ? "✓"
                        : "💍"

                    color:
                        itemTypesPage.showDisabled
                        ? theme.green
                        : theme.gold

                    font.pixelSize: 38

                    Layout.alignment: Qt.AlignHCenter
                }


                Label {
                    text:
                        itemTypesPage.showDisabled
                        ? "لا توجد أصناف معطلة"
                        : "لا توجد أصناف نشطة"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontSection

                    Layout.alignment: Qt.AlignHCenter
                }


                Label {
                    visible:
                        !itemTypesPage.showDisabled

                    text:
                        "اضغط على «صنف جديد» لإضافة أول صنف"

                    color: theme.textDisabled

                    font.family: "Cairo"
                    font.pixelSize: theme.fontTableHeader

                    Layout.alignment: Qt.AlignHCenter
                }
            }


            ListView {
                id: itemTypesList

                visible:
                    itemTypesPage.showDisabled
                    ? masterDataVM.disabledItemTypeCount > 0
                    : masterDataVM.itemTypeCount > 0

                anchors.fill: parent
                anchors.margins: 12

                clip: true
                spacing: 7

                model:
                    itemTypesPage.showDisabled
                    ? masterDataVM.inactiveItemTypes
                    : masterDataVM.itemTypes


                delegate: Rectangle {

                    required property var modelData

                    width: itemTypesList.width
                    height: 82

                    radius: theme.radiusSmall

                    color:
                        itemTypeMouse.containsMouse
                        && !itemTypesPage.showDisabled
                        ? theme.panelHover
                        : theme.bgTertiary

                    border.color:
                        itemTypesPage.showDisabled
                        ? theme.red
                        : theme.border

                    border.width: 1


                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 16
                        anchors.rightMargin: 16
                        spacing: 15


                        Rectangle {
                            Layout.preferredWidth: 42
                            Layout.preferredHeight: 42

                            radius: 21

                            color: theme.bgSecondary

                            border.color:
                                itemTypesPage.showDisabled
                                ? theme.red
                                : theme.green

                            border.width: 1


                            Label {
                                anchors.centerIn: parent

                                text:
                                    itemTypesPage.showDisabled
                                    ? "⛔"
                                    : "💍"

                                font.pixelSize: theme.fontPageTitle
                            }
                        }


                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2


                            Label {
                                text:
                                    modelData.name
                                    ? modelData.name
                                    : "—"

                                color:
                                    itemTypesPage.showDisabled
                                    ? theme.textMuted
                                    : theme.textPrimary

                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                                font.bold: true
                            }


                            Label {
                                text:
                                    modelData.code
                                    ? "الكود: "
                                      + modelData.code
                                    : "بدون كود"

                                color: theme.textMuted

                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader
                            }


                            Label {
                                text:
                                    modelData.default_category_code
                                    ? "الفئة الافتراضية: "
                                      + modelData.default_category_code
                                    : "بدون فئة افتراضية"

                                color:
                                    modelData.default_category_code
                                    ? theme.gold
                                    : theme.textDisabled

                                font.family: "Cairo"
                                font.pixelSize: theme.fontCaption
                            }


                            Label {
                                visible:
                                    !!modelData.notes
                                    && modelData.notes.length > 0

                                text:
                                    modelData.notes
                                    ? modelData.notes
                                    : ""

                                color: theme.textDisabled

                                font.family: "Cairo"
                                font.pixelSize: theme.fontCaption

                                elide: Text.ElideRight

                                Layout.fillWidth: true
                            }
                        }


                        Label {
                            text:
                                "#" + modelData.id

                            color: theme.textDisabled

                            font.family: "Cairo"
                            font.pixelSize: theme.fontCaption
                        }


                        Button {
                            visible:
                                itemTypesPage.showDisabled

                            text:
                                "↻  إعادة تفعيل"

                            font.family: "Cairo"

                            onClicked: {

                                reactivateItemTypeDialog.itemTypeId =
                                    Number(modelData.id)

                                reactivateItemTypeDialog.itemTypeName =
                                    modelData.name
                                    ? modelData.name
                                    : ""

                                reactivateItemTypeDialog.open()
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: 1
                            Layout.preferredHeight: 46
                            color: theme.border
                            visible: itemTypesPage.showDisabled
                        }

                        DisabledDeleteZone {
                            visible: itemTypesPage.showDisabled
                            everUsed: modelData.ever_used !== false
                            buttonName: "deleteDisabledItemType"
                            blockedName: "deleteBlockedItemType"
                            onDeleteRequested: deleteMasterDialog.ask("itemType", Number(modelData.id), modelData.name || "")
                        }


                        Label {
                            visible:
                                !itemTypesPage.showDisabled

                            text:
                                "تعديل  ›"

                            color: theme.gold

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader
                        }
                    }


                    MouseArea {
                        id: itemTypeMouse

                        anchors.fill: parent

                        enabled:
                            !itemTypesPage.showDisabled

                        hoverEnabled: true

                        cursorShape:
                            enabled
                            ? Qt.PointingHandCursor
                            : Qt.ArrowCursor

                        onClicked:
                            editItemTypeDialog.openItemType(
                                modelData
                            )
                    }
                }
            }
        }
    }
}
