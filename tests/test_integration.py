import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
if os.name == "nt" and "WINDIR" in os.environ:
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from shiboken6 import delete

import db_connection as db
from label_records import LabelRecord
from main import load_interface
from qt_controller import AppController


@unittest.skipUnless(os.environ.get("BARTENDER_TEST_TEMPLATE"), "Укажите BARTENDER_TEST_TEMPLATE для проверки PostgreSQL + BarTender")
class IntegrationTest(unittest.TestCase):
    def test_isolated_postgresql_and_bartender(self):
        template = Path(os.environ["BARTENDER_TEST_TEMPLATE"])
        self.assertTrue(template.is_file())
        mtime = template.stat().st_mtime_ns
        initdb = shutil.which("initdb")
        pg_ctl = shutil.which("pg_ctl")
        self.assertIsNotNone(initdb, "initdb должен быть доступен через PATH")
        self.assertIsNotNone(pg_ctl, "pg_ctl должен быть доступен через PATH")
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            data = root / "data"
            password = secrets.token_hex(24)
            pwfile = root / "password.txt"
            pwfile.write_text(password + "\n", encoding="ascii")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            subprocess.run([initdb, "-D", str(data), "-U", "test_admin", "-A", "scram-sha-256", "--pwfile", str(pwfile),
                            "--no-locale", "-E", "UTF8"], check=True, stdout=subprocess.DEVNULL, timeout=30)
            pwfile.unlink()
            try:
                subprocess.run([pg_ctl, "start", "-D", str(data), "-l", str(root / "postgres.log"), "-o",
                                f"-h 127.0.0.1 -p {port}", "-w", "-t", "12"], check=True, timeout=17)
                config = dict(host="127.0.0.1", port=port, user="test_admin", password=password, connect_timeout=3)
                self.assertTrue(db.create_label_database(config))
                self.assertTrue(db.add_operator_number(config, "007"))
                record = LabelRecord.from_fields("007", str(template), "0012", "Интеграционный тест")
                db.save_label_record(config, record)
                self.verify_window(config, record)
                self.assertEqual(template.stat().st_mtime_ns, mtime)
            finally:
                subprocess.run([pg_ctl, "stop", "-D", str(data), "-m", "fast", "-w", "-t", "10"],
                               stdout=subprocess.DEVNULL, timeout=14)

    def verify_window(self, config, record):
        if QGuiApplication.instance() is None:
            QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        type(self).app = QGuiApplication.instance() or QGuiApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        controller = AppController()
        engine = load_interface(controller)
        window = engine.rootObjects()[0]

        def wait():
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                QTest.qWait(20)
                if not (controller.dbBusy or controller.defining or controller._field_worker_active
                        or controller._preview_worker_active):
                    return
            self.fail(controller.consoleText)

        def wait_image():
            image = window.findChild(QObject, 'labelPreviewImage')
            for _ in range(150):
                QTest.qWait(20)
                if image.property('visible'):
                    return
            self.fail(f"Изображение не показано: {controller.previewStatus}\n{controller.consoleText}")

        def click(name):
            item = window.findChild(QObject, name)
            self.assertTrue(item.property("enabled"), name)
            point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

        try:
            controller._apply_config(config)
            controller.loadLabels()
            wait()
            self.assertEqual(controller.labels.rowCount(), 1)
            controller.selectLabel(0)
            wait()
            self.assertTrue(controller.previewSource.startswith('data:image/png;base64,'), controller.consoleText)
            wait_image()
            click("defineFieldsButton")
            wait()
            self.assertGreater(controller.fields.rowCount(), 0, controller.consoleText)
            self.assertEqual(controller.fields.data(controller.fields.index(0, 2)), "!")
            wait_image()
            click("saveLabelButton")
            wait()
            self.assertEqual(len(db.load_label_fields(config, record)), controller.fields.rowCount())
            self.assertEqual(controller.fields.data(controller.fields.index(0, 2)), "")
        finally:
            window.close()
            delete(engine)
            controller._timer.stop()
            delete(controller)