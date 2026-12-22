import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs as Native
import QtQuick.Controls.Material as MaterialStyle
import QtQuick.Controls.Universal as UniversalStyle
import QtQuick.Layouts

ApplicationWindow {
    id: editor
    objectName: "labelEditor"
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
    property bool editing: false
    property string operatorNumber: ""
    property string errorText: ""
    property var editorFields: []
    property var editorFieldValues: []
    property bool modal: false
    visible: false
    modality: Qt.NonModal
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
    width: 580
    height: 460
    minimumWidth: 420
    minimumHeight: 300
    title: editing ? "Редактировать данные" : "Добавить запись"
    font.pointSize: 12

    function open() {
        show()
        requestActivate()
    }

    function closeWindow() {
        hide()
    }

    function launch(edit) {
        const record = backend.prepareEditor(edit)
        editing = edit
        operatorNumber = record.operatorNumber
        operatorBox.currentIndex = operatorBox.find(operatorNumber)
        article.text = record.article
        nameField.text = record.labelName
        pathField.text = record.labelPath
        labelTypeBox.currentIndex = record.labelType ? labelTypeBox.find(record.labelType) : -1
        editorFields = record.fields ?? []
        const values = []
        for (let i = 0; i < editorFields.length; ++i)
            values.push(editorFields[i].value ?? "")
        editorFieldValues = values
        errorText = ""
        open()
    }

    function setFieldValue(index, value) {
        editorFieldValues[index] = value
    }

    function collectFields() {
        const result = []
        for (let i = 0; i < editorFields.length; ++i)
            result.push({ name: editorFields[i].name, value: editorFieldValues[i] ?? "" })
        return result
    }

    function submit(save) {
        const labelType = labelTypeBox.currentIndex >= 0 ? labelTypeBox.currentText : ""
        errorText = backend.submitEditorFull(operatorNumber, article.text, nameField.text, pathField.text,
                                             labelType, save, collectFields())
        if (!errorText)
            closeWindow()
    }

    Connections {
        target: editor.backend
        function onOperatorsChanged() { operatorBox.currentIndex = operatorBox.find(editor.operatorNumber) }
        function onOperatorAdded(number) {
            if (editor.visible) {
                editor.operatorNumber = number
                operatorBox.currentIndex = operatorBox.find(number)
            }
        }
    }

    Item {
        anchors.fill: parent
        ScrollView {
            id: editorScroll
            anchors.fill: parent
            anchors.margins: 18
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: editorScroll.availableWidth
                spacing: 14

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: basicGrid.implicitHeight + 36
                    radius: 10
                    color: editor.palette.base
                    border.color: editor.palette.mid
                    border.width: 1

                    GridLayout {
                        id: basicGrid
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 18
                        columns: 2
                        columnSpacing: 16
                        rowSpacing: 12

                        Label { text: "Номер оператора"; font.pointSize: 12; Layout.preferredWidth: 190 }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ComboBox {
                                id: operatorBox
                                objectName: "operatorCombo"
                                font.pointSize: 12
                                Layout.fillWidth: true
                                enabled: !editor.backend.dbBusy
                                model: editor.backend.operatorNumbers
                                displayText: editor.operatorNumber || "Выберите номер"
                                onActivated: editor.operatorNumber = currentText
                            }
                            Button {
                                objectName: "addOperatorButton"
                                font.pointSize: 12
                                text: "Добавить номер"
                                enabled: !editor.backend.dbBusy
                                onClicked: {
                                    numberField.text = ""
                                    operatorDialog.errorText = ""
                                    operatorDialog.open()
                                    numberField.forceActiveFocus()
                                }
                            }
                        }

                        Label { text: "Артикул"; font.pointSize: 12; Layout.preferredWidth: 190 }
                        TextField {
                            id: article
                            objectName: "editorArticle"
                            font.pointSize: 12
                            Layout.fillWidth: true
                            placeholderText: "До 10 символов"
                            onAccepted: editor.submit(false)
                        }

                        Label { text: "Наименование этикетки"; font.pointSize: 12; Layout.preferredWidth: 190 }
                        TextField {
                            id: nameField
                            objectName: "editorName"
                            font.pointSize: 12
                            Layout.fillWidth: true
                            onAccepted: editor.submit(false)
                        }

                        Label { text: "Тип этикетки"; font.pointSize: 12; Layout.preferredWidth: 190 }
                        ComboBox {
                            id: labelTypeBox
                            objectName: "editorLabelType"
                            Layout.preferredWidth: 220
                            font.pointSize: 12
                            model: ["Штучная", "Итоговая"]
                            displayText: currentIndex >= 0 ? currentText : "Выберите тип"
                        }

                        Label { text: "Путь к этикетке"; font.pointSize: 12; Layout.preferredWidth: 190 }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            TextField {
                                id: pathField
                                objectName: "editorPath"
                                font.pointSize: 12
                                Layout.fillWidth: true
                                onAccepted: editor.submit(false)
                            }
                            Button {
                                objectName: "browseLabelButton"
                                font.pointSize: 12
                                text: "Обзор…"
                                onClicked: labelFileDialog.open()
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    visible: editor.editorFields.length > 0
                    implicitHeight: fieldsColumn.implicitHeight + 36
                    radius: 10
                    color: editor.palette.base
                    border.color: editor.palette.mid
                    border.width: 1

                    ColumnLayout {
                        id: fieldsColumn
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 18
                        spacing: 8

                        Label {
                            text: "Поля этикетки"
                            font.bold: true
                            font.pointSize: 13
                        }

                        Repeater {
                            model: editor.editorFields
                            delegate: RowLayout {
                                required property int index
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 12
                                Label {
                                    id: fieldLabel
                                    text: (modelData.description && modelData.description.length > 0)
                                        ? modelData.description : modelData.name
                                    font.bold: modelData.system === true
                                    font.pointSize: 12
                                    Layout.preferredWidth: 200
                                    elide: Text.ElideRight
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    HoverHandler { id: fieldHover }
                                    ToolTip.visible: fieldHover.hovered && modelData.name !== text
                                    ToolTip.delay: 400
                                    ToolTip.text: modelData.name
                                }
                                TextField {
                                    objectName: "editorField_" + index
                                    font.pointSize: 12
                                    Layout.fillWidth: true
                                    text: editor.editorFieldValues[index] ?? ""
                                    maximumLength: modelData.maxLength !== undefined && modelData.maxLength > 0
                                        ? modelData.maxLength : 32767
                                    onTextEdited: editor.setFieldValue(index, text)
                                    onAccepted: editor.submit(false)
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    visible: editor.errorText.length > 0
                    implicitHeight: editorError.implicitHeight + 24
                    radius: 8
                    color: editor.palette.alternateBase
                    border.color: editor.palette.brightText
                    border.width: 1

                    Label {
                        id: editorError
                        objectName: "editorError"
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.margins: 12
                        wrapMode: Text.Wrap
                        color: editor.palette.brightText
                        visible: text.length > 0
                        text: editor.errorText
                    }
                }
            }
        }
    }

    footer: Rectangle {
        color: editor.palette.window
        implicitHeight: 60

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 18
            anchors.rightMargin: 18
            spacing: 10

            Item { Layout.fillWidth: true }
            Button {
                objectName: "editorCancel"
                font.pointSize: 12
                text: "Отмена"
                Layout.preferredHeight: 32
                onClicked: editor.closeWindow()
            }
            Button {
                objectName: "editorApply"
                font.pointSize: 12
                text: editor.editing ? "Применить" : "Добавить"
                Layout.preferredHeight: 32
                onClicked: editor.submit(false)
            }
            Button {
                objectName: "editorSave"
                font.pointSize: 12
                text: "Сохранить данные"
                Layout.preferredHeight: 32
                enabled: !editor.backend.dbBusy
                palette.button: "#2f6f48"
                palette.buttonText: "white"
                MaterialStyle.Material.background: "#2f6f48"
                MaterialStyle.Material.foreground: "white"
                onClicked: editor.submit(true)
            }
        }
    }

    Native.FileDialog {
        id: labelFileDialog
        objectName: "labelFileDialog"
        title: "Выбрать этикетку"
        nameFilters: ["Этикетки BarTender (*.btw)", "Все файлы (*)"]
        onAccepted: pathField.text = editor.backend.localPath(selectedFile)
    }

    Dialog {
        id: operatorDialog
        objectName: "operatorDialog"
        property string errorText: ""
        parent: editor.contentItem
        anchors.centerIn: parent
        title: "Добавить номер оператора"
        modal: true
        closePolicy: Popup.CloseOnEscape
        width: 360
        function acceptNumber() {
            errorText = editor.backend.addOperator(numberField.text)
            if (!errorText)
                close()
        }
        contentItem: ColumnLayout {
            TextField {
                id: numberField
                objectName: "operatorNumberInput"
                placeholderText: "Номер оператора"
                Layout.fillWidth: true
                onAccepted: operatorDialog.acceptNumber()
            }
            Label { text: operatorDialog.errorText; Layout.fillWidth: true; wrapMode: Text.Wrap; color: editor.palette.brightText }
        }
        footer: DialogButtonBox {
            Button { objectName: "operatorCancel"; text: "Отмена"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole; onClicked: operatorDialog.close() }
            Button { objectName: "operatorAccept"; text: "Добавить"; DialogButtonBox.buttonRole: DialogButtonBox.ActionRole; onClicked: operatorDialog.acceptNumber() }
        }
    }
}