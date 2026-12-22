# Интерфейс: PySide6 (Qt Quick / QML); PostgreSQL: psycopg[binary].
# Для предпросмотра .btw и чтения неподдерживаемых версий нужны pywin32 и BarTender на Windows.
# Установка зависимостей: python -m pip install -r requirements.txt

import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from qt_controller import AppController, startup_qt_style


def load_interface(controller: AppController) -> QQmlApplicationEngine:
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": controller})
    path = Path(__file__).resolve().parent / "qml" / "Main.qml"
    engine.load(QUrl.fromLocalFile(str(path)))
    if not engine.rootObjects():
        raise RuntimeError(f"Не удалось загрузить интерфейс: {path}")
    return engine


def main() -> int:
    app = QGuiApplication(sys.argv)
    style = startup_qt_style()
    QQuickStyle.setStyle(style)
    controller = AppController(style)
    engine = load_interface(controller)

    def restart() -> None:
        started, _ = QProcess.startDetached(sys.executable, [str(Path(__file__).resolve()), *sys.argv[1:]])
        if started:
            app.quit()
        else:
            print("Не удалось перезапустить программу. Откройте её заново вручную.")

    controller.restartRequested.connect(restart)
    try:
        QTimer.singleShot(0, controller.start)
        with redirect_stdout(controller.stream), redirect_stderr(controller.stream):
            return app.exec()
    finally:
        for window in engine.rootObjects():
            window.close()
        del engine


if __name__ == "__main__":
    raise SystemExit(main())
