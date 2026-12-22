import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    required property var dataModel
    required property var widths
    property int selectedRow: -1
    property int elasticColumn: widths.length - 1
    property int markerColumn: -1
    property int editableColumn: -1
    property color systemRowColor: "transparent"
    property bool autoScrollBottom: false
    property int boldColumn: -1
    property string boldValue: ""
    signal rowClicked(int row)
    signal rowDoubleClicked(int row)
    signal cellEdited(int row, int column, string value)
    padding: 0

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        HorizontalHeaderView {
            id: tableHeader
            objectName: root.objectName + "Header"
            Layout.fillWidth: true
            syncView: table
            clip: true
            resizableColumns: true
            delegate: Rectangle {
                required property var display
                required property int column
                color: root.palette.button
                implicitHeight: 34
                implicitWidth: root.widths[column]
                Text {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 8
                    text: parent.display ?? ""
                    textFormat: Text.PlainText
                    color: root.palette.buttonText
                    font.bold: true
                    font.pointSize: 10
                    verticalAlignment: Text.AlignVCenter
                    horizontalAlignment: parent.column === root.markerColumn ? Text.AlignHCenter : Text.AlignLeft
                    elide: Text.ElideRight
                }
            }
        }

        TableView {
            id: table
            objectName: root.objectName + "View"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: root.dataModel
            columnSpacing: 1
            rowSpacing: 1
            rowHeightProvider: function(row) { return 31 }
            columnWidthProvider: function(column) {
                const manual = explicitColumnWidth(column)
                if (manual >= 0)
                    return Math.max(34, manual)
                const proposed = root.widths[column]
                if (column !== root.elasticColumn)
                    return proposed
                let others = 18
                for (let i = 0; i < root.widths.length; ++i) {
                    if (i !== column) {
                        const measured = explicitColumnWidth(i)
                        others += Math.max(34, measured < 0 ? root.widths[i] : measured) + columnSpacing
                    }
                }
                return Math.max(proposed, table.width - others)
            }
            onWidthChanged: forceLayout()
            onContentHeightChanged: if (root.autoScrollBottom) Qt.callLater(scrollToEnd)
            function scrollToEnd() {
                if (!root.autoScrollBottom)
                    return
                const bottom = Math.max(0, contentHeight - height)
                if (contentY !== bottom)
                    contentY = bottom
            }
            Connections {
                target: table.model
                function onModelReset() { if (root.autoScrollBottom) Qt.callLater(table.scrollToEnd) }
                function onRowsInserted() { if (root.autoScrollBottom) Qt.callLater(table.scrollToEnd) }
            }
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }

            delegate: Rectangle {
                id: cell
                required property int row
                required property int column
                required property var display
                required property bool systemField
                required property var cellTooltip
                required property bool boldRow
                readonly property bool highlighted: row === root.selectedRow
                color: highlighted ? root.palette.highlight : (systemField ? root.systemRowColor : (row % 2 ? root.palette.alternateBase : root.palette.base))
                Text {
                    visible: cell.column !== root.editableColumn
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 8
                    text: cell.display ?? ""
                    textFormat: Text.PlainText
                    color: cell.highlighted ? root.palette.highlightedText : root.palette.text
                    font.pointSize: 11
                    font.bold: cell.boldRow || (cell.column === root.boldColumn && cell.display === root.boldValue)
                    verticalAlignment: Text.AlignVCenter
                    horizontalAlignment: cell.column === root.markerColumn ? Text.AlignHCenter : Text.AlignLeft
                    elide: Text.ElideRight
                }
                TextField {
                    visible: cell.column === root.editableColumn
                    anchors.fill: parent
                    anchors.margins: 2
                    text: cell.display ?? ""
                    color: root.palette.text
                    font.pointSize: 11
                    font.bold: cell.boldRow || (cell.column === root.boldColumn && cell.display === root.boldValue)
                    selectByMouse: true
                    leftPadding: 6
                    rightPadding: 6
                    background: Rectangle {
                        color: cell.systemField ? root.systemRowColor : root.palette.base
                        border.color: root.palette.mid
                        border.width: 1
                        radius: 2
                    }
                    onEditingFinished: {
                        if (text !== (cell.display ?? ""))
                            root.cellEdited(cell.row, cell.column, text)
                    }
                }
                TapHandler {
                    enabled: cell.column !== root.editableColumn
                    onTapped: root.rowClicked(cell.row)
                    onDoubleTapped: root.rowDoubleClicked(cell.row)
                }
                HoverHandler { id: hover }
                ToolTip.visible: hover.hovered && (cell.cellTooltip ?? cell.display ?? "") !== ""
                ToolTip.delay: 700
                ToolTip.text: cell.cellTooltip ?? cell.display ?? ""
            }
        }
    }
}
