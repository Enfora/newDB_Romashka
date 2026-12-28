import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material as MaterialStyle
import QtQuick.Layouts

Dialog {
    id: armDialog
    objectName: "armDialog"
    required property var backend
    modal: true
    closePolicy: Popup.CloseOnEscape
    x: 0
    y: 0
    width: parent ? parent.width : 0
    height: parent ? parent.height : 0
    title: "АРМ"
    onAboutToShow: backend.arm.clearPrintInbox()
    onAboutToHide: backend.arm.closeSession()

    contentItem: Item {
        SplitView {
            anchors.fill: parent
            anchors.margins: 16
            orientation: Qt.Horizontal
            handle: Rectangle {
                implicitWidth: 8
                color: SplitHandle.pressed ? "#2868a8"
                    : (SplitHandle.hovered ? "#7d8c9e"
                    : (armDialog.backend.theme === "dark" ? "#454f60" : "#d8e0ec"))
                HoverHandler { cursorShape: Qt.SplitHCursor }
            }

            ColumnLayout {
                SplitView.preferredWidth: 430
                SplitView.minimumWidth: 360
                SplitView.fillHeight: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: selectedInfo.implicitHeight + 20
                    radius: 6
                    color: armDialog.palette.alternateBase
                    border.color: armDialog.palette.mid
                    border.width: 1

                    ColumnLayout {
                        id: selectedInfo
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 10
                        spacing: 4
                        Label {
                            objectName: "armSelectedArticle"
                            Layout.fillWidth: true
                            text: "Артикул: " + armDialog.backend.arm.selectedArticle
                            font.bold: true
                            font.pointSize: 12
                            elide: Text.ElideRight
                        }
                        Label {
                            objectName: "armSelectedLabelName"
                            Layout.fillWidth: true
                            text: "Наименование: " + armDialog.backend.arm.selectedLabelName
                            font.pointSize: 12
                            wrapMode: Text.Wrap
                        }
                    }
                }

                Rectangle {
                    objectName: "armCurrentWeightBlock"
                    Layout.fillWidth: true
                    implicitHeight: 110
                    radius: 6
                    color: armDialog.backend.theme === "dark" ? "#1b2430" : "#eef4fb"
                    border.color: armDialog.palette.mid
                    border.width: 1

                    ColumnLayout {
                        anchors.centerIn: parent
                        spacing: 2
                        Label {
                            Layout.alignment: Qt.AlignHCenter
                            text: "Текущий вес"
                            font.pointSize: 10
                            opacity: 0.75
                        }
                        Label {
                            objectName: "armCurrentWeight"
                            Layout.alignment: Qt.AlignHCenter
                            text: armDialog.backend.arm.currentWeightText + " кг"
                            font.pointSize: 28
                            font.bold: true
                        }
                    }
                }

                Rectangle {
                    objectName: "armTotalWeightBlock"
                    Layout.fillWidth: true
                    implicitHeight: 90
                    radius: 6
                    color: armDialog.backend.theme === "dark" ? "#1b2430" : "#eef4fb"
                    border.color: armDialog.palette.mid
                    border.width: 1

                    ColumnLayout {
                        anchors.centerIn: parent
                        spacing: 2
                        Label {
                            Layout.alignment: Qt.AlignHCenter
                            text: "Общий вес"
                            font.pointSize: 10
                            opacity: 0.75
                        }
                        Label {
                            objectName: "armTotalWeight"
                            Layout.alignment: Qt.AlignHCenter
                            text: armDialog.backend.arm.totalWeightText + " кг"
                            font.pointSize: 22
                            font.bold: true
                        }
                    }
                }

                Label {
                    objectName: "armStatus"
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    text: armDialog.backend.arm.status
                }

                Label {
                    objectName: "armPackInfo"
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: "Изделий в пачке: " + armDialog.backend.arm.countPieces
                        + " / " + armDialog.backend.arm.packSize
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 7
                    Button {
                        objectName: "armStartButton"
                        text: "Начать"
                        onClicked: armDialog.backend.armStart()
                    }
                    Button {
                        objectName: "armStopButton"
                        text: "Остановить"
                        onClicked: armDialog.backend.armStop()
                    }
                    Button {
                        objectName: "armClosePackButton"
                        text: "Закрыть пачку"
                        palette.button: "#d97b1c"
                        palette.buttonText: "white"
                        MaterialStyle.Material.background: "#d97b1c"
                        MaterialStyle.Material.foreground: "white"
                        onClicked: armDialog.backend.armClosePack()
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 7
                    Button {
                        objectName: "armTestButton"
                        text: "Тест"
                        onClicked: armDialog.backend.armTest()
                    }
                    Item { Layout.fillWidth: true }
                    Button {
                        objectName: "armCloseButton"
                        text: "Закрыть"
                        onClicked: armDialog.close()
                    }
                }

                Button {
                    objectName: "armPrintButton"
                    text: "Печать"
                    Layout.fillWidth: true
                    enabled: historyTable.selectedRow >= 0
                             && armDialog.backend.arm.canPrintHistory(historyTable.selectedRow)
                    onClicked: armDialog.backend.arm.printHistory(historyTable.selectedRow)
                }

                Item { Layout.fillHeight: true }
            }

            ColumnLayout {
                SplitView.fillWidth: true
                SplitView.minimumWidth: 300
                SplitView.fillHeight: true
                spacing: 6

                Label {
                    objectName: "armHistoryTableName"
                    text: "История взвешиваний"
                    font.bold: true
                }

                DataTable {
                    id: historyTable
                    objectName: "armHistoryTable"
                    onRowClicked: function(row) { selectedRow = row }
                    Connections {
                        target: historyTable.dataModel
                        function onModelReset() {
                            historyTable.selectedRow = historyTable.dataModel.rowCount() - 1
                        }
                    }
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    dataModel: armDialog.backend.arm.history
                    widths: [170, 120, 100, 140]
                    elasticColumn: 3
                    autoScrollBottom: true
                }
            }
        }
    }
}
