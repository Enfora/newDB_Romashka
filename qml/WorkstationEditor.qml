import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material as MaterialStyle
import QtQuick.Controls.Universal as UniversalStyle
import QtQuick.Layouts

ApplicationWindow {
    id: workstationEditor
    objectName: "workstationEditor"
    required property var backend
    readonly property bool dark: backend.theme === "dark" || (backend.theme === "system" && Application.styleHints.colorScheme === Qt.ColorScheme.Dark)
    MaterialStyle.Material.theme: dark ? MaterialStyle.Material.Dark : MaterialStyle.Material.Light
    UniversalStyle.Universal.theme: dark ? UniversalStyle.Universal.Dark : UniversalStyle.Universal.Light
    palette.window: dark ? "#252830" : "#f1f3f6"
    readonly property color foreground: dark ? "#ededf1" : "#172232"
    palette.windowText: foreground
    palette.base: dark ? "#292e37" : "#ffffff"
    palette.alternateBase: dark ? "#313841" : "#f3f7fb"
    palette.text: foreground
    palette.button: dark ? "#353d49" : "#e3eaf3"
    palette.buttonText: foreground
    palette.highlight: dark ? "#255e93" : "#2868a8"
    palette.highlightedText: "#ffffff"
    palette.brightText: dark ? "#ff9b9b" : "#9b2424"
    color: palette.window
    property string activeId: ""
    property string errorText: ""
    visible: false
    modality: Qt.NonModal
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
    width: 640
    height: 480
    minimumWidth: 500
    minimumHeight: 360
    title: "Рабочие места операторов"
    font.pointSize: 12

    function launch() {
        clearForm()
        backend.loadWorkstations()
        show()
        requestActivate()
    }

    function clearForm() {
        activeId = ""
        numberField.text = ""
        unitPrinterField.text = ""
        totalPrinterField.text = ""
        ipField.text = ""
        errorText = ""
        workstationList.currentIndex = -1
    }

    function selectWorkstation(index) {
        const items = backend.workstations
        if (index < 0 || index >= items.length)
            return
        const item = items[index]
        activeId = item.id
        numberField.text = item.operatorNumber ?? ""
        unitPrinterField.text = item.unitPrinter ?? ""
        totalPrinterField.text = item.totalPrinter ?? ""
        ipField.text = item.ipAddress ?? ""
        errorText = ""
        workstationList.currentIndex = index
    }

    function save() {
        errorText = backend.saveWorkstation(activeId, numberField.text, unitPrinterField.text,
                                            totalPrinterField.text, ipField.text)
        if (!errorText.length)
            clearForm()
    }

    function removeSelected() {
        errorText = backend.deleteWorkstation(activeId)
        if (!errorText.length)
            clearForm()
    }

    Rectangle {
        anchors.fill: parent
        color: workstationEditor.palette.window

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 12

            Label {
                text: "Рабочие места операторов"
                font.pointSize: 14
                font.bold: true
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 150
                radius: 10
                color: workstationEditor.palette.base
                border.color: workstationEditor.palette.mid
                border.width: 1

                ListView {
                    id: workstationList
                    objectName: "workstationList"
                    anchors.fill: parent
                    anchors.margins: 6
                    clip: true
                    model: workstationEditor.backend.workstations
                    spacing: 2
                    delegate: Rectangle {
                        required property var modelData
                        required property int index
                        width: workstationList.width
                        height: 34
                        radius: 4
                        color: ListView.isCurrentItem
                            ? workstationEditor.palette.highlight
                            : workstationEditor.palette.base
                        Text {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 8
                            text: modelData.operatorNumber
                                + "   |   " + (modelData.unitPrinter || "—")
                                + "   |   " + (modelData.totalPrinter || "—")
                                + "   |   " + (modelData.ipAddress || "—")
                            color: ListView.isCurrentItem
                                ? workstationEditor.palette.highlightedText
                                : workstationEditor.palette.text
                            elide: Text.ElideRight
                        }
                        MouseArea {
                            anchors.fill: parent
                            onClicked: workstationEditor.selectWorkstation(index)
                        }
                    }
                    ScrollBar.vertical: ScrollBar {}
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: formGrid.implicitHeight + 32
                radius: 10
                color: workstationEditor.palette.base
                border.color: workstationEditor.palette.mid
                border.width: 1

                GridLayout {
                    id: formGrid
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 16
                    columns: 2
                    columnSpacing: 16
                    rowSpacing: 10

                    Label { text: "Номер оператора"; font.pointSize: 12; Layout.preferredWidth: 170 }
                    TextField {
                        id: numberField
                        objectName: "workstationOperatorNumber"
                        font.pointSize: 12
                        Layout.fillWidth: true
                        placeholderText: "Номер оператора"
                        onAccepted: workstationEditor.save()
                    }

                    Label { text: "Принтер штучной"; font.pointSize: 12; Layout.preferredWidth: 170 }
                    TextField {
                        id: unitPrinterField
                        objectName: "workstationUnitPrinter"
                        font.pointSize: 12
                        Layout.fillWidth: true
                        placeholderText: "Оставьте пустым для вывода в PDF"
                        onAccepted: workstationEditor.save()
                        TapHandler {
                            onTapped: {
                                workstationEditor.backend.refreshPrinters()
                                unitPrinterMenu.open()
                            }
                        }
                        Menu {
                            id: unitPrinterMenu
                            objectName: "workstationUnitPrinterMenu"
                            y: unitPrinterField.height
                            width: unitPrinterField.width
                            Instantiator {
                                model: workstationEditor.backend.printers
                                delegate: MenuItem {
                                    required property string modelData
                                    text: modelData
                                    onTriggered: unitPrinterField.text = modelData
                                }
                                onObjectAdded: (index, item) => unitPrinterMenu.insertItem(index, item)
                                onObjectRemoved: (index, item) => unitPrinterMenu.removeItem(index, item)
                            }
                        }
                    }

                    Label { text: "Принтер итоговой"; font.pointSize: 12; Layout.preferredWidth: 170 }
                    TextField {
                        id: totalPrinterField
                        objectName: "workstationTotalPrinter"
                        font.pointSize: 12
                        Layout.fillWidth: true
                        placeholderText: "Оставьте пустым для вывода в PDF"
                        onAccepted: workstationEditor.save()
                        TapHandler {
                            onTapped: {
                                workstationEditor.backend.refreshPrinters()
                                totalPrinterMenu.open()
                            }
                        }
                        Menu {
                            id: totalPrinterMenu
                            objectName: "workstationTotalPrinterMenu"
                            y: totalPrinterField.height
                            width: totalPrinterField.width
                            Instantiator {
                                model: workstationEditor.backend.printers
                                delegate: MenuItem {
                                    required property string modelData
                                    text: modelData
                                    onTriggered: totalPrinterField.text = modelData
                                }
                                onObjectAdded: (index, item) => totalPrinterMenu.insertItem(index, item)
                                onObjectRemoved: (index, item) => totalPrinterMenu.removeItem(index, item)
                            }
                        }
                    }

                    Label { text: "IP-адрес весов"; font.pointSize: 12; Layout.preferredWidth: 170 }
                    TextField {
                        id: ipField
                        objectName: "workstationIpAddress"
                        font.pointSize: 12
                        Layout.fillWidth: true
                        placeholderText: "Например, 192.168.0.10"
                        onAccepted: workstationEditor.save()
                    }
                }
            }

            Label {
                objectName: "workstationError"
                Layout.fillWidth: true
                visible: workstationEditor.errorText.length > 0
                wrapMode: Text.Wrap
                color: workstationEditor.palette.brightText
                text: workstationEditor.errorText
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Button {
                    objectName: "workstationAddButton"
                    text: "Добавить рабочее место"
                    enabled: !workstationEditor.backend.dbBusy
                    onClicked: workstationEditor.clearForm()
                }
                Button {
                    objectName: "workstationSaveButton"
                    text: "Сохранить"
                    enabled: !workstationEditor.backend.dbBusy
                    onClicked: workstationEditor.save()
                }
                Button {
                    objectName: "workstationDeleteButton"
                    text: "Удалить рабочее место"
                    enabled: !workstationEditor.backend.dbBusy && workstationEditor.activeId.length > 0
                    onClicked: workstationEditor.removeSelected()
                }
                Item { Layout.fillWidth: true }
                Button {
                    objectName: "workstationCloseButton"
                    text: "Закрыть"
                    onClicked: workstationEditor.hide()
                }
            }
        }
    }
}
