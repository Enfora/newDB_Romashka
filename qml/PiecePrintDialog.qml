import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material as MaterialStyle
import QtQuick.Layouts

Dialog {
    id: pieceDialog
    objectName: "piecePrintDialog"
    required property var backend
    modal: true
    closePolicy: Popup.CloseOnEscape
    title: "Печать штучных этикеток"
    anchors.centerIn: parent
    width: 420
    onAboutToShow: backend.arm.clearPdfOutput()
    onAboutToHide: backend.arm.clearPdfOutput()

    readonly property bool countValid: {
        var text = String(pieceCount.text).trim()
        return /^\d+$/.test(text) && parseInt(text, 10) >= 1
    }
    readonly property bool weightValid: {
        var text = String(pieceWeight.text).trim().replace(",", ".")
        return /^\d{1,12}(\.\d{1,3})?$/.test(text) && parseFloat(text) > 0
    }

    function printLabels() {
        if (!countValid || !weightValid)
            return
        backend.arm.printPieceLabels(parseInt(String(pieceCount.text).trim(), 10),
                                     String(pieceWeight.text).trim())
    }

    contentItem: ColumnLayout {
        spacing: 10

        Label { text: "Количество этикеток:" }
        TextField {
            id: pieceCount
            objectName: "pieceCountField"
            Layout.fillWidth: true
            text: "1"
            inputMethodHints: Qt.ImhDigitsOnly
            validator: IntValidator { bottom: 1; top: 99999 }
            onAccepted: pieceWeight.forceActiveFocus()
        }

        Label { text: "Вес, кг (формат 15.3):" }
        TextField {
            id: pieceWeight
            objectName: "pieceWeightField"
            Layout.fillWidth: true
            placeholderText: "0.000"
            inputMethodHints: Qt.ImhFormattedNumbersOnly
            validator: RegularExpressionValidator { regularExpression: /^\d{0,12}([.,]\d{0,3})?$/ }
            onAccepted: pieceDialog.printLabels()
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 7
            Item { Layout.fillWidth: true }
            Button {
                objectName: "piecePrintButton"
                implicitWidth: 120
                implicitHeight: 32
                text: "Распечатать"
                enabled: pieceDialog.countValid && pieceDialog.weightValid
                opacity: enabled ? 1.0 : 0.4
                palette.button: "#2563a8"
                palette.buttonText: "white"
                MaterialStyle.Material.background: "#2563a8"
                MaterialStyle.Material.foreground: "white"
                onClicked: pieceDialog.printLabels()
            }
            Button {
                objectName: "pieceCloseButton"
                implicitWidth: 90
                implicitHeight: 32
                text: "Закрыть"
                onClicked: pieceDialog.close()
            }
        }
    }
}
