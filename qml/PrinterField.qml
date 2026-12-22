import QtQuick
import QtQuick.Controls

TextField {
    id: root
    required property var backend
    property string settingKey: ""
    text: backend.config[settingKey] ?? ""
    onTextEdited: backend.setConfigValue(settingKey, text)

    TapHandler {
        onTapped: {
            root.backend.refreshPrinters()
            menu.open()
        }
    }

    Menu {
        id: menu
        objectName: root.objectName + "Menu"
        y: root.height
        width: root.width
        Instantiator {
            model: root.backend.printers
            delegate: MenuItem {
                required property string modelData
                text: modelData
                onTriggered: root.backend.setConfigValue(root.settingKey, modelData)
            }
            onObjectAdded: (index, item) => menu.insertItem(index, item)
            onObjectRemoved: (index, item) => menu.removeItem(index, item)
        }
    }
}
