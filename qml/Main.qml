import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material as MaterialStyle
import QtQuick.Controls.Universal as UniversalStyle
import QtQuick.Dialogs as Native
import QtQuick.Layouts

ApplicationWindow {
    id: window
    objectName: "mainWindow"
    required property var backend
    width: 1180
    height: 640
    minimumWidth: 1020
    minimumHeight: 470
    visible: true
    title: "Этикетки BarTender"
    onClosing: {
        if (armDialog.visible)
            armDialog.close()
        if (pieceDialog.visible)
            pieceDialog.close()
    }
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

    menuBar: MenuBar {
        objectName: "mainMenu"
        Menu {
            title: "Файл"
            MenuItem { objectName: "importSettingsItem"; text: "Загрузить настройки"; onTriggered: configFileDialog.open() }
            MenuItem { objectName: "saveSettingsItem"; text: "Сохранить настройки"; onTriggered: window.backend.saveSettings() }
            MenuSeparator {}
            MenuItem { objectName: "quitItem"; text: "Выход"; onTriggered: window.close() }
        }
        Menu {
            title: "База данных"
            MenuItem { objectName: "testDbItem"; text: "Тест соединения"; enabled: !window.backend.dbBusy; onTriggered: window.backend.databaseCommand("test") }
            MenuItem { objectName: "createDbItem"; text: "Создать базу данных"; enabled: !window.backend.dbBusy; onTriggered: window.backend.databaseCommand("create") }
            MenuItem { objectName: "dropDbItem"; text: "Удалить базу данных"; enabled: !window.backend.dbBusy; onTriggered: dropDialog.open() }
            MenuSeparator {}
            MenuItem { objectName: "workstationsButton"; text: "Рабочие места"; enabled: !window.backend.dbBusy; onTriggered: workstationEditor.launch() }
        }
        Menu {
            title: "Тема"
            MenuItem { objectName: "systemThemeItem"; text: "Системная"; checkable: true; checked: window.backend.theme === "system"; onTriggered: window.backend.chooseTheme("system") }
            MenuItem { objectName: "lightThemeItem"; text: "Светлая"; checkable: true; checked: window.backend.theme === "light"; onTriggered: window.backend.chooseTheme("light") }
            MenuItem { objectName: "darkThemeItem"; text: "Тёмная"; checkable: true; checked: window.backend.theme === "dark"; onTriggered: window.backend.chooseTheme("dark") }
            MenuSeparator {}
            Menu {
                id: qtStyleMenu
                objectName: "qtStyleMenu"
                title: "Стиль Qt"
                Instantiator {
                    model: window.backend.qtStyles
                    delegate: MenuItem {
                        required property string modelData
                        objectName: "qtStyle_" + modelData
                        text: modelData
                        checkable: true
                        checked: window.backend.qtStyle === modelData
                        onTriggered: {
                            if (window.backend.chooseStyle(modelData))
                                restartStyleDialog.open()
                        }
                    }
                    onObjectAdded: (index, item) => qtStyleMenu.insertItem(index, item)
                    onObjectRemoved: (index, item) => qtStyleMenu.removeItem(item)
                }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        TabBar {
            id: tabs
            objectName: "mainTabs"
            Layout.fillWidth: true
            TabButton { objectName: "labelsTab"; text: "Список этикеток" }
            TabButton { objectName: "connectionTab"; text: "Подключение к БД" }
            TabButton { objectName: "consoleTab"; text: "Консоль" }
        }

        SwipeView {
            objectName: "tabPages"
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: tabs.currentIndex
            clip: true
            // Перелистываем по вкладкам, не перехватывая прокрутку таблиц и разделитель.
            interactive: false

            Pane {
                id: labelsPage
                enabled: SwipeView.isCurrentItem
                readonly property bool ready: !window.backend.dbBusy && !window.backend.defining
                function filter() { window.backend.setFilters(operatorFilter.text, articleFilter.text, labelNameFilter.text) }
                padding: 12
                ColumnLayout {
                    anchors.fill: parent
                    spacing: 8
                    RowLayout {
                        spacing: 7
                        Flickable {
                            id: toolbarViewport
                            objectName: "toolbarViewport"
                            Layout.fillWidth: true
                            Layout.preferredHeight: actions.implicitHeight + (contentWidth > width ? toolbarScroll.implicitHeight : 0)
                            contentWidth: Math.max(actions.implicitWidth, width)
                            contentHeight: height
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds
                            flickableDirection: Flickable.HorizontalFlick
                            ScrollBar.horizontal: ScrollBar {
                                id: toolbarScroll
                                policy: toolbarViewport.contentWidth > toolbarViewport.width ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                            }
                            RowLayout {
                                id: actions
                                width: Math.max(implicitWidth, toolbarViewport.width)
                                spacing: 7
                                Button {
                                id: addLabelButton
                                objectName: "addLabelButton"
                                implicitWidth: 36
                                ToolTip.visible: hovered
                                ToolTip.text: "Добавить запись"
                                enabled: labelsPage.ready
                                onClicked: editor.launch(false)
                                contentItem: Item {
                                    implicitWidth: 16
                                    implicitHeight: 16
                                    Rectangle {
                                        width: 16
                                        height: 2
                                        radius: 1
                                        color: window.foreground
                                        anchors.centerIn: parent
                                    }
                                    Rectangle {
                                        width: 2
                                        height: 16
                                        radius: 1
                                        color: window.foreground
                                        anchors.centerIn: parent
                                    }
                                }
                            }
                                Button {
                                    objectName: "deleteLabelButton"
                                    implicitWidth: 36
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Удалить запись"
                                    enabled: labelsPage.ready && window.backend.selectedRow >= 0
                                    onClicked: {
                                        if (window.backend.selectedPersisted)
                                            deleteDialog.open()
                                        else
                                            window.backend.deleteSelected()
                                    }
                                    contentItem: Item {
                                        implicitWidth: 16
                                        implicitHeight: 16
                                        Rectangle {
                                            width: 16
                                            height: 2
                                            radius: 1
                                            color: window.foreground
                                            anchors.centerIn: parent
                                        }
                                    }
                                }
                                Button {
                                    objectName: "editLabelButton"
                                    implicitWidth: 36
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Редактировать данные"
                                    enabled: labelsPage.ready && window.backend.selectedRow >= 0
                                    onClicked: editor.launch(true)
                                    contentItem: Canvas {
                                        implicitWidth: 16
                                        implicitHeight: 16
                                        property color strokeColor: window.foreground
                                        onStrokeColorChanged: requestPaint()
                                        onPaint: {
                                            var ctx = getContext("2d")
                                            ctx.reset()
                                            ctx.strokeStyle = strokeColor
                                            ctx.lineWidth = 1.8
                                            ctx.lineJoin = "round"
                                            ctx.lineCap = "round"
                                            ctx.beginPath()
                                            ctx.moveTo(3, 13)
                                            ctx.lineTo(4.2, 9.8)
                                            ctx.lineTo(11.3, 2.7)
                                            ctx.lineTo(13.3, 4.7)
                                            ctx.lineTo(6.2, 11.8)
                                            ctx.closePath()
                                            ctx.moveTo(4.2, 9.8)
                                            ctx.lineTo(6.2, 11.8)
                                            ctx.moveTo(9.8, 4.2)
                                            ctx.lineTo(11.8, 6.2)
                                            ctx.stroke()
                                        }
                                    }
                                }
                                Button {
                                    objectName: "copyLabelButton"
                                    text: "Копировать"
                                    enabled: labelsPage.ready && window.backend.selectedRow >= 0
                                    onClicked: window.backend.copySelected()
                                }

                                Button {
                                    objectName: "loadLabelsButton"
                                    implicitWidth: 36
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Загрузить данные"
                                    enabled: !window.backend.dbBusy
                                    onClicked: window.backend.loadLabels()
                                    contentItem: Canvas {
                                        implicitWidth: 16
                                        implicitHeight: 16
                                        property color strokeColor: window.foreground
                                        onStrokeColorChanged: requestPaint()
                                        onPaint: {
                                            var ctx = getContext("2d")
                                            ctx.reset()
                                            ctx.strokeStyle = strokeColor
                                            ctx.lineWidth = 1.5
                                            ctx.lineJoin = "round"
                                            ctx.lineCap = "round"
                                            ctx.beginPath()
                                            ctx.moveTo(2.5, 2.5)
                                            ctx.lineTo(11, 2.5)
                                            ctx.lineTo(13.5, 5)
                                            ctx.lineTo(13.5, 13.5)
                                            ctx.lineTo(2.5, 13.5)
                                            ctx.closePath()
                                            ctx.moveTo(8, 5.5)
                                            ctx.lineTo(8, 10.5)
                                            ctx.moveTo(5.8, 8.5)
                                            ctx.lineTo(8, 10.7)
                                            ctx.lineTo(10.2, 8.5)
                                            ctx.stroke()
                                        }
                                    }
                                }
                                Button {
                                    objectName: "saveLabelButton"
                                    implicitWidth: 36
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Сохранить данные"
                                    enabled: labelsPage.ready && window.backend.selectedRow >= 0
                                    onClicked: window.backend.saveSelected()
                                    contentItem: Canvas {
                                        implicitWidth: 16
                                        implicitHeight: 16
                                        property color strokeColor: window.foreground
                                        onStrokeColorChanged: requestPaint()
                                        onPaint: {
                                            var ctx = getContext("2d")
                                            ctx.reset()
                                            ctx.strokeStyle = strokeColor
                                            ctx.lineWidth = 1.5
                                            ctx.lineJoin = "round"
                                            ctx.lineCap = "round"
                                            ctx.beginPath()
                                            ctx.moveTo(2.5, 2.5)
                                            ctx.lineTo(11, 2.5)
                                            ctx.lineTo(13.5, 5)
                                            ctx.lineTo(13.5, 13.5)
                                            ctx.lineTo(2.5, 13.5)
                                            ctx.closePath()
                                            ctx.moveTo(5, 2.5)
                                            ctx.lineTo(5, 6)
                                            ctx.lineTo(10.5, 6)
                                            ctx.lineTo(10.5, 2.5)
                                            ctx.moveTo(5, 13.5)
                                            ctx.lineTo(5, 9.5)
                                            ctx.lineTo(11, 9.5)
                                            ctx.lineTo(11, 13.5)
                                            ctx.stroke()
                                        }
                                    }
                                }
                                BusyIndicator { objectName: "busyIndicator"; Layout.preferredHeight: 24; Layout.preferredWidth: 24; running: window.backend.dbBusy || window.backend.defining; visible: running }
                                Item { Layout.fillWidth: true }
                            }
                        }
                        Item {
                            Layout.preferredWidth: fieldsTable.width
                            Layout.preferredHeight: commandRow.implicitHeight
                            Layout.alignment: Qt.AlignTop
                            RowLayout {
                                id: commandRow
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                spacing: 7
                                Button {
                                    id: defineButton
                                    objectName: "defineFieldsButton"
                                    implicitWidth: 80
                                    implicitHeight: 32
                                    text: window.backend.defining ? "Сравниваю…" : "ОПР"
                                    icon.source: "icons/read-data.svg"
                                    icon.width: 16
                                    icon.height: 16
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Считать данные"
                                    enabled: labelsPage.ready && window.backend.selectedPath.length > 0
                                    palette.button: "#2f6f48"
                                    palette.buttonText: "white"
                                    MaterialStyle.Material.background: "#2f6f48"
                                    MaterialStyle.Material.foreground: "white"
                                    onClicked: window.backend.defineFields()
                                }
                                Button {
                                    objectName: "defineFieldsWithValuesButton"
                                    implicitWidth: 80
                                    implicitHeight: 32
                                    text: "ОПР ЗЧ"
                                    enabled: labelsPage.ready && window.backend.selectedPath.length > 0
                                    palette.button: "#2f6f48"
                                    palette.buttonText: "white"
                                    MaterialStyle.Material.background: "#2f6f48"
                                    MaterialStyle.Material.foreground: "white"
                                    onClicked: window.backend.defineFieldsWithValues()
                                }
                                Item { Layout.fillWidth: true }
                                Button {
                                    id: pieceButton
                                    objectName: "pieceButton"
                                    implicitWidth: 80
                                    implicitHeight: 32
                                    text: "ШТУЧ"
                                    enabled: labelsPage.ready && window.backend.selectedPath.length > 0
                                        && window.backend.selectedLabelType !== "Итоговая"
                                    opacity: enabled ? 1.0 : 0.4
                                    palette.button: "#2563a8"
                                    palette.buttonText: "white"
                                    MaterialStyle.Material.background: "#2563a8"
                                    MaterialStyle.Material.foreground: "white"
                                    contentItem: Text {
                                        text: pieceButton.text
                                        font: pieceButton.font
                                        color: pieceButton.palette.buttonText
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    onClicked: window.backend.openPiecePrint()
                                }
                                Button {
                                    id: armButton
                                    objectName: "armButton"
                                    implicitWidth: 80
                                    implicitHeight: 32
                                    text: "АРМ"
                                    enabled: labelsPage.ready && window.backend.selectedPath.length > 0
                                        && window.backend.selectedLabelType !== "Итоговая"
                                    opacity: enabled ? 1.0 : 0.4
                                    palette.button: "#2563a8"
                                    palette.buttonText: "white"
                                    MaterialStyle.Material.background: "#2563a8"
                                    MaterialStyle.Material.foreground: "white"
                                    contentItem: Text {
                                        text: armButton.text
                                        font: armButton.font
                                        color: armButton.palette.buttonText
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                    onClicked: window.backend.openArm()
                                }
                            }
                        }
                    }
                    RowLayout {
                        spacing: 7
                        Label { text: "Место оператора:" }
                        TextField { id: operatorFilter; objectName: "operatorFilter"; Layout.preferredWidth: 130; onTextChanged: labelsPage.filter() }
                        Label { text: "Артикул:"; Layout.leftMargin: 8 }
                        TextField { id: articleFilter; objectName: "articleFilter"; Layout.preferredWidth: 120; onTextChanged: labelsPage.filter() }
                        Label { text: "Наименование этикетки:"; Layout.leftMargin: 8 }
                        TextField { id: labelNameFilter; objectName: "labelNameFilter"; Layout.preferredWidth: 210; onTextChanged: labelsPage.filter() }
                        Item { Layout.fillWidth: true }
                    }
                    SplitView {
                        objectName: "previewSplit"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        orientation: Qt.Vertical
                        handle: Rectangle {
                            implicitWidth: 8
                            implicitHeight: 8
                            visible: previewPanel.expanded
                            color: SplitHandle.pressed ? "#2868a8" : (SplitHandle.hovered ? "#7d8c9e" : (window.dark ? "#454f60" : "#d8e0ec"))
                            HoverHandler { cursorShape: Qt.SplitVCursor }
                        }
                        SplitView {
                            objectName: "tablesSplit"
                            SplitView.fillHeight: true
                            SplitView.minimumHeight: 130
                            orientation: Qt.Horizontal
                            handle: Rectangle {
                                implicitWidth: 9
                                implicitHeight: 9
                                color: SplitHandle.pressed ? "#2868a8" : (SplitHandle.hovered ? "#7d8c9e" : (window.dark ? "#454f60" : "#d8e0ec"))
                                HoverHandler { cursorShape: Qt.SplitHCursor }
                            }
                            DataTable {
                                objectName: "labelsTable"
                                SplitView.fillWidth: true
                                SplitView.minimumWidth: 330
                                dataModel: window.backend.labels
                                selectedRow: window.backend.selectedRow
                                widths: [125, 80, 280, 105]
                                elasticColumn: 2
                                boldColumn: 3
                                boldValue: "Итоговая"
                                onRowClicked: row => window.backend.selectLabel(row)
                                onRowDoubleClicked: row => window.backend.editLabel(row)
                            }
                            DataTable {
                                id: fieldsTable
                                objectName: "fieldsTable"
                                SplitView.minimumWidth: 225
                                SplitView.preferredWidth: 350
                                dataModel: window.backend.fields
                                widths: [115, 115, 36]
                                elasticColumn: 1
                                markerColumn: 2
                                editableColumn: 1
                                systemRowColor: window.dark ? "#3d3520" : "#fff1cc"
                                onCellEdited: (row, column, value) => window.backend.saveFieldValue(row, value)
                            }
                        }
                        Pane {
                            id: previewPanel
                            objectName: "previewPanel"
                            readonly property bool expanded: window.backend.previewExpanded
                            readonly property real collapsedHeight: previewToggle.implicitHeight + topPadding + bottomPadding
                            SplitView.minimumHeight: expanded ? 110 : collapsedHeight
                            SplitView.maximumHeight: expanded ? Infinity : collapsedHeight
                            SplitView.preferredHeight: 245
                            padding: 8
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 6
                                Button {
                                    id: previewToggle
                                    objectName: "previewToggle"
                                    text: previewPanel.expanded ? "▾  Предпросмотр этикетки" : "▸  Предпросмотр этикетки"
                                    font.bold: true
                                    onClicked: window.backend.setPreviewExpanded(!previewPanel.expanded)
                                }
                                Rectangle {
                                    visible: previewPanel.expanded
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    color: window.palette.base
                                    clip: true
                                    Image {
                                        id: labelPreview
                                        objectName: "labelPreviewImage"
                                        anchors.fill: parent
                                        anchors.margins: 6
                                        fillMode: Image.PreserveAspectFit
                                        cache: false
                                        source: window.backend.previewSource
                                        visible: status === Image.Ready
                                        TapHandler {
                                            enabled: labelPreview.status === Image.Ready
                                            onDoubleTapped: previewFullscreen.open()
                                        }
                                    }
                                    Label {
                                        objectName: "previewMessage"
                                        anchors.centerIn: parent
                                        width: Math.max(0, parent.width - 16)
                                        horizontalAlignment: Text.AlignHCenter
                                        wrapMode: Text.Wrap
                                        visible: !labelPreview.visible
                                        text: labelPreview.status === Image.Error ? "Не удалось показать изображение." : window.backend.previewStatus
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Pane {
                enabled: SwipeView.isCurrentItem
                padding: 16
                ColumnLayout {
                    anchors.left: parent.left
                    anchors.top: parent.top
                    width: Math.min(parent.width, 720)
                    spacing: 9
                    Repeater {
                        model: [ ["host", "Хост"], ["port", "Порт"], ["dbname", "Имя базы данных"],
                                 ["user", "Пользователь"], ["password", "Пароль"], ["connect_timeout", "Тайм-аут, сек."] ]
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            Label { text: modelData[1]; Layout.preferredWidth: 220 }
                            TextField {
                                objectName: "config_" + modelData[0]
                                Layout.fillWidth: true
                                text: window.backend.config[modelData[0]] ?? ""
                                echoMode: modelData[0] === "password" ? TextInput.Password : TextInput.Normal
                                onTextEdited: window.backend.setConfigValue(modelData[0], text)
                            }
                        }
                    }
                    Label { text: "Системные настройки"; font.bold: true; Layout.topMargin: 8 }
                    RowLayout {
                        Layout.fillWidth: true
                        Label { text: "Определение стабильного веса"; Layout.preferredWidth: 220 }
                        TextField {
                            objectName: "config_stability_threshold"
                            Layout.fillWidth: true
                            text: window.backend.config["stability_threshold"] ?? ""
                            placeholderText: "Кол-во стабильных взвешиваний"
                            onTextEdited: window.backend.setConfigValue("stability_threshold", text)
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Label { text: "Интервал опроса весов, с"; Layout.preferredWidth: 220 }
                        TextField {
                            objectName: "config_poll_interval"
                            Layout.fillWidth: true
                            text: window.backend.config["poll_interval"] ?? ""
                            placeholderText: "Интервал опроса, с"
                            onTextEdited: window.backend.setConfigValue("poll_interval", text)
                        }
                    }
                }
            }

            Pane {
                enabled: SwipeView.isCurrentItem
                padding: 12
                ScrollView {
                    anchors.fill: parent
                    TextArea {
                        id: consoleArea
                        objectName: "consoleText"
                        readOnly: true
                        selectByMouse: true
                        textFormat: TextEdit.PlainText
                        wrapMode: TextEdit.Wrap
                        font.family: "Consolas"
                        text: window.backend.consoleText
                        onTextChanged: cursorPosition = length
                    }
                }
            }
        }
    }

    Connections {
        target: window.backend
        function onSettingsLoaded() { tabs.currentIndex = 1 }
        function onArmRequested() { window.requestActivate(); armDialog.open() }
        function onPiecePrintRequested() { window.requestActivate(); pieceDialog.open() }
        function onEditLabelRequested() { editor.launch(true) }
    }

    LabelEditor { id: editor; backend: window.backend }
    WorkstationEditor { id: workstationEditor; backend: window.backend }
    ArmDialog { id: armDialog; parent: Overlay.overlay; backend: window.backend }
    PiecePrintDialog { id: pieceDialog; parent: Overlay.overlay; backend: window.backend }

    Popup {
        id: previewFullscreen
        objectName: "previewFullscreen"
        parent: Overlay.overlay
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        padding: 0
        x: 0
        y: 0
        width: parent ? parent.width : 0
        height: parent ? parent.height : 0
        background: Rectangle { color: "#000000" }
        contentItem: Image {
            objectName: "previewFullscreenImage"
            anchors.fill: parent
            source: window.backend.previewSource
            fillMode: Image.PreserveAspectFit
            cache: false
        }
    }

    Native.FileDialog {
        id: configFileDialog
        objectName: "configFileDialog"
        title: "Загрузить параметры подключения"
        nameFilters: ["Файлы JSON (*.json)"]
        onAccepted: window.backend.importSettings(selectedFile)
    }

    Dialog {
        id: restartStyleDialog
        objectName: "restartStyleDialog"
        anchors.centerIn: parent
        modal: true
        title: "Стиль Qt сохранён"
        width: 460
        contentItem: Label {
            wrapMode: Text.Wrap
            text: "Стиль «" + window.backend.qtStyle + "» применяется после перезапуска. Несохранённые правки будут потеряны."
        }
        footer: DialogButtonBox {
            Button { text: "Позже"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole; onClicked: restartStyleDialog.close() }
            Button {
                objectName: "restartStyleButton"
                text: "Перезапустить"
                enabled: !window.backend.dbBusy && !window.backend.defining
                DialogButtonBox.buttonRole: DialogButtonBox.ActionRole
                onClicked: { restartStyleDialog.close(); window.backend.restart() }
            }
        }
    }

    Dialog {
        id: deleteDialog
        objectName: "deleteLabelDialog"
        anchors.centerIn: parent
        modal: true
        title: "Удаление этикетки"
        width: 460
        standardButtons: Dialog.Yes | Dialog.No
        contentItem: Label { wrapMode: Text.Wrap; text: "Удалить выбранную этикетку и сохранённые поля из базы данных? Файл .btw не изменится." }
        onAccepted: window.backend.deleteSelected()
    }

    Dialog {
        id: dropDialog
        objectName: "dropDatabaseDialog"
        anchors.centerIn: parent
        modal: true
        title: "Удаление базы данных"
        width: 460
        standardButtons: Dialog.Yes | Dialog.No
        contentItem: Label {
            wrapMode: Text.Wrap
            text: "Удалить DataForLabel на сервере " + window.backend.config.host + ":" + window.backend.config.port + "? Все данные в базе будут удалены безвозвратно."
        }
        onAccepted: window.backend.databaseCommand("drop")
    }
}
