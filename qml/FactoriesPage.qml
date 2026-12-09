import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: factoriesPage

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
                    text: "🏭 إدارة المصانع"

                    color: theme.gold

                    font.family: "Cairo"
                    font.pixelSize: theme.fontPageTitle
                    font.bold: true
                }


                Label {
                    text:
                        "إضافة وتعديل وتعطيل وإعادة تفعيل المصانع"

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
                title: "المصانع النشطة"
                value: masterDataVM.factoryCount.toString()
                accentColor: theme.green
            }


            SummaryBox {
                title: "المصانع المعطلة"
                value: masterDataVM.disabledFactoryCount.toString()
                accentColor: theme.red
            }


            SummaryBox {
                title: "إجمالي المصانع"
                value: masterDataVM.allFactoryCount.toString()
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
                        + masterDataVM.factoryCount

                    checkable: true
                    checked: !factoriesPage.showDisabled

                    onClicked:
                        factoriesPage.showDisabled = false
                }


                Button {
                    text:
                        "⛔  المعطلة  "
                        + masterDataVM.disabledFactoryCount

                    checkable: true
                    checked: factoriesPage.showDisabled

                    onClicked:
                        factoriesPage.showDisabled = true
                }


                Item {
                    Layout.fillWidth: true
                }


                Button {
                    text: "＋  مصنع جديد"

                    font.family: "Cairo"
                    font.bold: true

                    onClicked: {
                        factoryNameField.text = ""
                        factoryCodeField.text = ""
                        factoryNotesField.text = ""
                        factoryDialogError.text = ""

                        newFactoryDialog.open()

                        factoryNameField.forceActiveFocus()
                    }
                }
            }
        }


        ActionMessageBox { scope: "factories"; objectName: "factoriesMessage" }


        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            ColumnLayout {
                visible:
                    factoriesPage.showDisabled
                    ? masterDataVM.disabledFactoryCount === 0
                    : masterDataVM.factoryCount === 0

                anchors.centerIn: parent
                spacing: 8


                Label {
                    text:
                        factoriesPage.showDisabled
                        ? "✓"
                        : "🏭"

                    color:
                        factoriesPage.showDisabled
                        ? theme.green
                        : theme.gold

                    font.pixelSize: 38

                    Layout.alignment: Qt.AlignHCenter
                }


                Label {
                    text:
                        factoriesPage.showDisabled
                        ? "لا توجد مصانع معطلة"
                        : "لا توجد مصانع نشطة"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontSection

                    Layout.alignment: Qt.AlignHCenter
                }
            }


            ListView {
                id: factoriesList

                visible:
                    factoriesPage.showDisabled
                    ? masterDataVM.disabledFactoryCount > 0
                    : masterDataVM.factoryCount > 0

                anchors.fill: parent
                anchors.margins: 12

                clip: true
                spacing: 7

                model:
                    factoriesPage.showDisabled
                    ? masterDataVM.inactiveFactories
                    : masterDataVM.factories


                delegate: Rectangle {

                    required property var modelData

                    width: factoriesList.width
                    height: 76

                    radius: theme.radiusSmall

                    color:
                        factoryMouse.containsMouse
                        && !factoriesPage.showDisabled
                        ? theme.panelHover
                        : theme.bgTertiary

                    border.color:
                        factoriesPage.showDisabled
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
                                factoriesPage.showDisabled
                                ? theme.red
                                : theme.goldDark

                            border.width: 1


                            Label {
                                anchors.centerIn: parent

                                text:
                                    factoriesPage.showDisabled
                                    ? "⛔"
                                    : "🏭"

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
                                    factoriesPage.showDisabled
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
                            text: "#" + modelData.id

                            color: theme.textDisabled

                            font.family: "Cairo"
                            font.pixelSize: theme.fontCaption
                        }


                        Button {
                            visible: factoriesPage.showDisabled

                            text: "↻  إعادة تفعيل"

                            font.family: "Cairo"

                            onClicked: {

                                reactivateFactoryDialog.factoryId =
                                    Number(modelData.id)

                                reactivateFactoryDialog.factoryName =
                                    modelData.name
                                    ? modelData.name
                                    : ""

                                reactivateFactoryDialog.open()
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: 1
                            Layout.preferredHeight: 46
                            color: theme.border
                            visible: factoriesPage.showDisabled
                        }

                        DisabledDeleteZone {
                            visible: factoriesPage.showDisabled
                            everUsed: modelData.ever_used !== false
                            buttonName: "deleteDisabledFactory"
                            blockedName: "deleteBlockedFactory"
                            onDeleteRequested: deleteMasterDialog.ask("factory", Number(modelData.id), modelData.name || "")
                        }


                        Label {
                            visible:
                                !factoriesPage.showDisabled

                            text: "تعديل  ›"

                            color: theme.gold

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader
                        }
                    }


                    MouseArea {
                        id: factoryMouse

                        anchors.fill: parent

                        enabled:
                            !factoriesPage.showDisabled

                        hoverEnabled: true

                        cursorShape:
                            enabled
                            ? Qt.PointingHandCursor
                            : Qt.ArrowCursor

                        onClicked:
                            editFactoryDialog.openFactory(
                                modelData
                            )
                    }
                }
            }
        }
    }
}
