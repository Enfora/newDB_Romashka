import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
if os.name == "nt" and "WINDIR" in os.environ:
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PySide6.QtCore import QBuffer, QIODevice, QMetaObject, QObject, QPointF, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtTest import QTest
from shiboken6 import delete

import db_connection as db
from label_jobs import LabelJobWriter
from label_records import LabelRecord
from main import load_interface
from qt_controller import AppController, startup_qt_style


class QmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QGuiApplication.instance() is None:
            QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.messages = []
        self.handler = qInstallMessageHandler(lambda level, context, text: self.messages.append(text))
        self.addCleanup(qInstallMessageHandler, self.handler)
        self.inbox = tempfile.TemporaryDirectory()
        self.addCleanup(self.inbox.cleanup)
        self.inbox_dir = Path(self.inbox.name) / "bartender_inbox"
        self.inbox_dir.mkdir()
        self.pdf_dir = Path(self.inbox.name) / "bartender_pdf"
        writer_patch = patch('arm.LabelJobWriter', side_effect=lambda *a, **k: LabelJobWriter(self.inbox_dir))
        writer_patch.start()
        self.addCleanup(writer_patch.stop)
        self.app_controller = AppController()
        self.engine = load_interface(self.app_controller)
        self.window = self.engine.rootObjects()[0]
        self.app.processEvents()

    def tearDown(self):
        self.wait_idle()
        self.window.close()
        delete(self.engine)
        self.app_controller._timer.stop()
        delete(self.app_controller)
        self.assertFalse([message for message in self.messages if "file:" in message and ".qml:" in message], self.messages)

    def find(self, name):
        obj = self.window.findChild(QObject, name)
        if obj is None:
            # Repeater задаёт визуального родителя, не обязательно QObject-родителя.
            items = [self.window.contentItem()]
            for top in QGuiApplication.allWindows():
                if top is self.window:
                    continue
                content = top.contentItem() if hasattr(top, "contentItem") else None
                if content is not None:
                    items.append(content)
            while items and obj is None:
                item = items.pop()
                try:
                    if item.objectName() == name:
                        obj = item
                    else:
                        items.extend(item.childItems())
                except RuntimeError:
                    continue
        self.assertIsNotNone(obj, name)
        return obj

    def click(self, name):
        item = self.find(name)
        self.assertTrue(item.property("visible"), name)
        self.assertTrue(item.property("enabled"), name)
        position = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        target = item.window() or self.window
        QTest.mouseClick(target, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, position)
        self.app.processEvents()

    def call(self, name, method):
        self.assertTrue(QMetaObject.invokeMethod(self.find(name), method))
        self.app.processEvents()

    def wait_idle(self):
        c = self.app_controller
        for _ in range(250):
            QTest.qWait(8)
            if not (c.dbBusy or c.defining or c._field_worker_active or c._preview_worker_active):
                c._poll()
                return
        self.fail("Background action did not finish")

    def test_menu_tabs_config_theme_and_console(self):
        c = self.app_controller
        tabs = self.find("mainTabs")
        self.assertEqual(tabs.property("currentIndex"), 0)
        with tempfile.TemporaryDirectory() as work, patch.object(db, "CONFIG_PATH", Path(work) / "db_config.json"):
            incoming = Path(work) / "import.json"
            incoming.write_text(json.dumps({"host": "test-server", "port": 5439, "password": "demo", "ip_address": "192.168.1.50"}), encoding="utf-8")
            self.call("importSettingsItem", "triggered")
            dialog = self.find("configFileDialog")
            self.assertTrue(dialog.property("visible"))
            dialog.setProperty("selectedFile", QUrl.fromLocalFile(str(incoming)))
            self.call("configFileDialog", "accepted")
            self.call("configFileDialog", "close")
            self.assertEqual(tabs.property("currentIndex"), 1)
            QTest.qWait(300)
            for key, value in (("host", "test-server"), ("port", "5439"), ("dbname", "postgres"),
                               ("user", "postgres"), ("password", "demo"), ("connect_timeout", "5")):
                self.assertEqual(self.find("config_" + key).property("text"), value)
            self.assertNotEqual(self.find("config_password").property("displayText"), "demo")
            self.assertEqual(self.find("config_host").property("displayText"), "test-server")
            self.assertNotIn("ip_address", c.config)
            self.assertEqual(self.find("config_stability_threshold").property("text"), "5")
            self.assertEqual(self.find("config_poll_interval").property("text"), "0.01")
            host = self.find("config_host")
            host.setProperty("text", "edited-host")
            self.call("config_host", "textEdited")
            stability = self.find("config_stability_threshold")
            stability.setProperty("text", "7")
            self.call("config_stability_threshold", "textEdited")
            poll = self.find("config_poll_interval")
            poll.setProperty("text", "0.25")
            self.call("config_poll_interval", "textEdited")
            self.call("saveSettingsItem", "triggered")
            saved = db.load_config()
            self.assertEqual(saved["host"], "edited-host")
            self.assertNotIn("ip_address", json.loads(db.CONFIG_PATH.read_text(encoding="utf-8")))
            self.assertEqual(saved["stability_threshold"], "7")
            self.assertEqual(saved["poll_interval"], "0.25")
            for name in ("dark", "light", "system"):
                self.call(name + "ThemeItem", "triggered")
                self.assertEqual(c.theme, name)
                self.assertEqual(db.load_config()["theme"], name)
            self.call("qtStyle_Material", "triggered")
            self.assertTrue(self.find("restartStyleDialog").property("visible"))
            self.assertEqual(startup_qt_style(), "Material")
            self.assertEqual(db.load_config()["host"], "edited-host")
            self.assertNotIn("qt_style", db._connection_settings(db.load_config()))
            restarted = []
            c.restartRequested.connect(lambda: restarted.append(True))
            self.click("restartStyleButton")
            self.assertEqual(restarted, [True])
            with patch('db_connection.check_connection') as connection, patch('db_connection.create_label_database', return_value=True) as create, patch('db_connection.drop_label_database', return_value=True) as drop:
                self.call("testDbItem", "triggered")
                self.wait_idle()
                self.call("createDbItem", "triggered")
                self.wait_idle()
                self.call("dropDbItem", "triggered")
                self.call("dropDatabaseDialog", "reject")
                drop.assert_not_called()
                self.call("dropDbItem", "triggered")
                self.call("dropDatabaseDialog", "accept")
                self.wait_idle()
                connection.assert_called_once()
                create.assert_called_once()
                drop.assert_called_once()
                self.assertEqual(tabs.property("currentIndex"), 1)
            self.click("consoleTab")
            with redirect_stdout(c.stream), redirect_stderr(c.stream):
                print("Стандартный вывод")
                import sys
                print("Стандартная ошибка", file=sys.stderr)
            self.wait_idle()
            console = self.find("consoleText")
            self.assertTrue(console.property("readOnly"))
            self.assertIn("Стандартная ошибка", console.property("text"))
            self.assertIn("Стандартный вывод", console.property("text"))
            self.click("labelsTab")
            self.click("connectionTab")
            self.assertEqual(tabs.property("currentIndex"), 1)

    def test_printers_are_workstation_only(self):
        legacy = {"host": "test-server", "unit_printer": "A", "total_printer": "B"}
        with tempfile.TemporaryDirectory() as work, patch.object(db, "CONFIG_PATH", Path(work) / "db_config.json"):
            db.CONFIG_PATH.write_text(json.dumps(legacy), encoding="utf-8")
            loaded = db.load_config()
            self.assertEqual(loaded["host"], "test-server")
            db.save_config(legacy)
            saved = json.loads(db.CONFIG_PATH.read_text(encoding="utf-8"))
            for key in ("unit_printer", "total_printer"):
                self.assertNotIn(key, loaded)
                self.assertNotIn(key, saved)
                self.assertNotIn(key, self.app_controller.config)
                self.assertIsNone(self.window.findChild(QObject, "config_" + key))

    def test_label_tables_filters_splitter_and_field_actions(self):
        c = self.app_controller

        def field_index(name):
            return next(i for i, row in enumerate(c.fields.rows()) if row[0] == name)
        first = LabelRecord.from_fields("001", "first.btw", "ABC", "Синяя")
        other = LabelRecord.from_fields("002", "second.btw", "BCD", "Красная")
        saved = [("Общее", "0001"), ("Лишнее", "из базы")]
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[first, other]) as labels, \
             patch('qt_controller.load_label_fields', return_value=saved), \
             patch('qt_controller.read_label_fields', return_value=[("Общее", "0002"), ("Новое", "шаблон")]) as read, \
             patch('db_connection.save_label_record') as save, \
             patch('db_connection.save_label_creation') as save_creation, \
             patch('db_connection.delete_label_record', return_value=True) as remove:
            c.start()
            self.wait_idle()
            self.assertEqual(c.labels.rowCount(), 2)
            self.click("loadLabelsButton")
            self.wait_idle()
            self.assertEqual(labels.call_count, 2)
            for control, value in (("operatorFilter", "001"), ("articleFilter", "ab"), ("labelNameFilter", "СИН")):
                self.find(control).setProperty("text", value)
                self.assertEqual(c.labels.rowCount(), 1)
            table = self.find("labelsTableView")
            self.assertEqual(c.selectedRow, -1)
            self.assertFalse(self.find("armButton").property("enabled"))
            point = table.mapToScene(QPointF(30, 15)).toPoint()
            QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            self.wait_idle()
            self.assertEqual(c.selectedRow, 0)
            self.assertTrue(self.find("armButton").property("enabled"))
            self.assertEqual(c.fields.rowCount(), 5)
            self.assertEqual([c.fields.data(c.fields.index(row, 0)) for row in range(5)],
                             ["GTIN (14 символов)", "Количество штук в пачке", "Лишнее", "Общее",
                              "Срок годности в днях"])
            self.assertEqual([c.fields.data(c.fields.index(row, 1)) for row in range(5)],
                             ["", "4", "из базы", "0001", "21"])
            self.assertTrue(c.fields.data(c.fields.index(0, 0), c.fields.SystemRole))
            self.assertTrue(c.fields.data(c.fields.index(1, 0), c.fields.SystemRole))
            self.assertFalse(c.fields.data(c.fields.index(2, 0), c.fields.SystemRole))
            self.assertTrue(c.fields.data(c.fields.index(4, 0), c.fields.SystemRole))
            self.click("armButton")
            QTest.qWait(50)
            dialog = self.find("armDialog")
            self.assertTrue(dialog.property("visible"))
            self.assertEqual(dialog.property("width"), self.window.property("width"))
            self.assertEqual(dialog.property("height"), self.window.property("height"))
            for name, text in (("armStartButton", "Начать"), ("armStopButton", "Остановить"),
                               ("armClosePackButton", "Закрыть пачку"), ("armCloseButton", "Закрыть")):
                button = self.find(name)
                self.assertEqual(button.property("text"), text)
                self.assertTrue(button.property("visible"))
            self.assertTrue(self.find("armCurrentWeightBlock").property("visible"))
            self.assertEqual(self.find("armCurrentWeight").property("text"), "0.000 кг")
            history_table = self.find("armHistoryTable")
            self.assertTrue(history_table.property("visible"))
            weight_left = self.find("armCurrentWeightBlock").mapToScene(QPointF(0, 0)).x()
            history_left = history_table.mapToScene(QPointF(0, 0)).x()
            self.assertLess(weight_left, history_left)
            pending = self.inbox_dir / "pending_total.xml"
            pending.write_bytes(b"<LabelJob/>")
            self.click("armStartButton")
            self.wait_idle()
            self.assertIn("Старт взвешивания.", c.consoleText)
            self.assertEqual(pending.read_bytes(), b"<LabelJob/>")
            self.click("armTestButton")
            self.wait_idle()
            QTest.qWait(60)
            self.assertIn("Тест: сгенерирован вес", c.consoleText)
            self.assertGreater(c.arm.currentWeight, 0)
            self.assertEqual(c.arm.countPieces, 1)
            self.assertGreater(c.arm.totalWeight, 0)
            self.assertNotEqual(self.find("armCurrentWeight").property("text"), "0.000 кг")
            self.assertEqual(c.arm.history.rowCount(), 1)
            self.assertEqual(c.arm.history.data(c.arm.history.index(0, 1)), "Штучная")
            self.assertIn("Тест", c.arm.history.data(c.arm.history.index(0, 3)))
            self.assertEqual(self.find("armHistoryTableName").property("text"),
                             "История взвешиваний")
            self.click("armClosePackButton")
            self.wait_idle()
            self.assertIn("Пачка закрыта.", c.consoleText)
            self.assertEqual(c.arm.history.rowCount(), 2)
            self.assertEqual(c.arm.history.data(c.arm.history.index(1, 3)), "Итоговый вес")
            self.assertEqual(c.arm.history.data(c.arm.history.index(1, 1)), "Итоговая")
            self.assertTrue(c.arm.history.data(c.arm.history.index(1, 3), c.arm.history.BoldRowRole))
            self.click("armStopButton")
            self.wait_idle()
            self.assertIn("Окончание взвешивания.", c.consoleText)
            self.click("armCloseButton")
            self.assertFalse(dialog.property("visible"))
            self.click("defineFieldsButton")
            self.wait_idle()
            read.assert_called_once_with("first.btw")
            self.assertEqual([c.fields.data(c.fields.index(row, 2)) for row in range(c.fields.rowCount())],
                             ["", "", "!", "", ""])
            self.assertNotIn("Лишнее", [row[0] for row in c.fields.rows()])
            self.assertEqual(c.fields.data(c.fields.index(field_index("Общее"), 1)), "0001")
            self.assertEqual(c.fields.data(c.fields.index(field_index("Новое"), 1)), "")
            self.click("saveLabelButton")
            self.wait_idle()
            self.assertEqual(save.call_args.kwargs["fields"],
                             [("Общее", "0001"), ("Новое", ""), ("pieces_entry", "4"), ("date_Expiration", "21"),
                              ("GTIN", "")])
            self.assertEqual(c.fields.rowCount(), 5)
            self.assertEqual(c.fields.data(c.fields.index(field_index("Общее"), 1)), "0001")
            self.assertEqual(c.saveFieldValue(field_index("Общее"), "0009"), "")
            self.wait_idle()
            self.assertEqual(dict(save.call_args.kwargs["fields"]),
                             {"date_Expiration": "21", "pieces_entry": "4", "Новое": "", "Общее": "0009",
                              "GTIN": ""})
            self.assertEqual(c.fields.data(c.fields.index(field_index("Общее"), 1)), "0009")
            self.assertEqual(c.fields.data(c.fields.index(field_index("Общее"), 2)), "")
            self.assertEqual(c.saveFieldValue(field_index("pieces_entry"), "8"), "")
            self.wait_idle()
            self.assertEqual(dict(save.call_args.kwargs["fields"])["pieces_entry"], "8")
            self.assertEqual(c.fields.data(c.fields.index(field_index("pieces_entry"), 1)), "8")
            self.assertIn("14", c.saveFieldValue(field_index("GTIN"), "123"))
            self.assertEqual(dict(save.call_args.kwargs["fields"])["GTIN"], "")
            self.assertEqual(c.saveFieldValue(field_index("GTIN"), "12345678901234"), "")
            self.wait_idle()
            self.assertEqual(dict(save.call_args.kwargs["fields"])["GTIN"], "12345678901234")
            self.assertEqual(c.fields.data(c.fields.index(field_index("GTIN"), 1)), "12345678901234")
            self.click("defineFieldsWithValuesButton")
            self.wait_idle()
            self.assertNotIn("Лишнее", [row[0] for row in c.fields.rows()])
            self.assertEqual(c.fields.data(c.fields.index(field_index("Общее"), 1)), "0002")
            self.assertEqual(c.fields.data(c.fields.index(field_index("Новое"), 1)), "шаблон")
            self.assertEqual(c.fields.data(c.fields.index(field_index("pieces_entry"), 1)), "8")
            self.assertEqual(c.fields.data(c.fields.index(field_index("date_Expiration"), 1)), "21")

            left = self.find("labelsTable")
            right = self.find("fieldsTable")
            width = right.width()
            seam = left.mapToScene(QPointF(left.width() + 4, left.height() / 2)).toPoint()
            QTest.mousePress(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, seam)
            QTest.mouseMove(self.window, seam - QPointF(100, 0).toPoint(), 60)
            QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, seam - QPointF(100, 0).toPoint())
            self.app.processEvents()
            self.assertGreater(right.width(), width)

            self.click("deleteLabelButton")
            self.call("deleteLabelDialog", "reject")
            remove.assert_not_called()
            self.click("deleteLabelButton")
            self.call("deleteLabelDialog", "accept")
            self.wait_idle()
            self.assertEqual(remove.call_args.args[1], first.id)
            self.assertEqual(c.fields.rowCount(), 0)
            for control in ("operatorFilter", "articleFilter", "labelNameFilter"):
                self.find(control).setProperty("text", "")
            self.assertEqual(c.labels.rowCount(), 1)

    def _read_jobs(self):
        jobs = []
        for path in sorted(self.inbox_dir.glob("*.btxml")):
            root = ET.parse(path).getroot()
            self.assertEqual(root.tag, "XMLScript")
            cmd = root.find("Command/Print")
            self.assertEqual(cmd.find("PrintSetup/PrintToFileName") is not None,
                             cmd.findtext("PrintSetup/Printer") == "PDF")
            job = {"format": cmd.findtext("Format"), "printer": cmd.findtext("PrintSetup/Printer")}
            job.update({item.get("Name"): item.findtext("Value") for item in cmd.findall("NamedSubString")})
            jobs.append((path.name, job))
        return jobs

    def _read_only_job(self):
        jobs = self._read_jobs()
        self.assertEqual(len(jobs), 1, jobs)
        return jobs[0][1]

    def test_arm_select_any_label_cache_and_print(self):
        c = self.app_controller
        first = LabelRecord.from_fields("001", "first.btw", "111", "Первая")
        second = LabelRecord.from_fields("002", "second.btw", "222", "Вторая")
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[first, second]), \
             patch('qt_controller.load_label_fields', side_effect=lambda cfg, row: [("Поле", row.article), ("bt_massa", "111")]) as load_fields:
            c.start()
            self.wait_idle()
            QTest.qWait(100)
            c.selectLabel(0)
            self.wait_idle()
            inbox = self.inbox_dir
            folder = inbox / "keep"
            folder.mkdir()
            for suffix in ("received", "failed", "btxml", "tmp", "xml"):
                (inbox / f"old.{suffix}").touch()
            self.click("armButton")
            QTest.qWait(100)
            self.assertEqual(list(inbox.iterdir()), [folder])
            self.assertEqual(c.arm.selectedLabelId, str(first.id))
            self.assertNotIn("armLabelCombo", [item.objectName() for item in self.window.findChildren(QObject)]
                             + [item.objectName() for item in self.window.contentItem().childItems()])
            self.assertEqual(self.find("armSelectedArticle").property("text"), "Артикул: 111")
            self.assertEqual(self.find("armSelectedLabelName").property("text"), "Наименование: Первая")
            (inbox / "pending.btxml").touch()
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            QTest.qWait(100)
            self.assertEqual(list(inbox.iterdir()), [folder])
            c.selectLabel(1)
            self.wait_idle()
            self.click("armButton")
            QTest.qWait(100)
            self.assertEqual(c.arm.selectedLabelId, str(second.id))
            self.assertEqual(self.find("armSelectedArticle").property("text"), "Артикул: 222")
            self.assertEqual(self.find("armSelectedLabelName").property("text"), "Наименование: Вторая")
            loaded_for_arm = load_fields.call_count
            self.assertFalse(self.find("armPrintButton").property("enabled"))
            self.assertEqual(self._read_jobs(), [])
            self.assertEqual(load_fields.call_count, loaded_for_arm)
            self.click("armCloseButton")
            self.assertEqual(list(inbox.iterdir()), [folder])

    def test_arm_total_label_uses_same_article_template_and_fields(self):
        c = self.app_controller
        unit = LabelRecord.from_fields("001", "unit.btw", "111", "Штучная метка", unit_printer="Принтер 1")
        total = LabelRecord.from_fields("001", "total.btw", "111", "Итоговая метка", "Итоговая")
        other = LabelRecord.from_fields("001", "other.btw", "999", "Чужая итоговая", "Итоговая")
        fields_by_path = {
            "unit.btw": [("Поле", "штучная"), ("bt_massa", "111")],
            "total.btw": [("Поле", "итоговая"), ("bt_massa", "111"), ("Номер партии", "777")],
            "other.btw": [("Поле", "чужая")],
        }
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[unit, total, other]), \
             patch('qt_controller.load_label_fields', side_effect=lambda cfg, row: fields_by_path[row.label_path]) as load_fields, \
             patch('db_connection.save_label_creation') as save_creation:
            c.start()
            self.wait_idle()
            QTest.qWait(100)
            unit_row = next(row for row in range(c.labels.rowCount())
                            if c.labels.data(c.labels.index(row, 2)) == "Штучная метка")
            c.selectLabel(unit_row)
            self.wait_idle()
            calls_before_arm = load_fields.call_count
            load_fields.side_effect = AssertionError("АРМ не должен запрашивать поля")
            self.click("armButton")
            QTest.qWait(100)
            self.assertEqual(c.arm.totalLabelId, str(total.id))
            loaded_for_arm = load_fields.call_count
            self.click("armStartButton")
            self.wait_idle()
            self.click("armTestButton")
            self.wait_idle()
            history = self.find("armHistoryTable")
            self.assertEqual(history.property("selectedRow"), 0)
            self.assertTrue(self.find("armPrintButton").property("enabled"))
            self.click("armClosePackButton")
            self.wait_idle()
            self.assertEqual(history.property("selectedRow"), 1)
            self.assertEqual(load_fields.call_count, loaded_for_arm)
            unit_job = next(job for name, job in self._read_jobs() if "_unit_" in name)
            total_job = next(job for name, job in self._read_jobs() if "_total_" in name)
            self.assertEqual(unit_job["format"], "unit.btw")
            self.assertEqual(unit_job["Поле"], "штучная")
            self.assertEqual(unit_job["printer"], "Принтер 1")
            self.assertEqual(total_job["format"], "total.btw")
            self.assertEqual(total_job["Поле"], "итоговая")
            self.assertEqual(total_job["Номер партии"], "777")
            self.assertEqual(total_job["printer"], "PDF")
            self.assertNotEqual(unit_job["bt_massa"], "111")
            self.assertEqual(total_job["bt_massa"], unit_job["bt_massa"])
            self.assertEqual(total_job["weight_1"], unit_job["bt_massa"])
            self.assertNotIn("weight_1", unit_job)
            self.click("armPrintButton")
            self.assertEqual(self._read_jobs()[-1][1], total_job)
            save_creation.assert_not_called()
            self.assertEqual(load_fields.call_count, calls_before_arm)
            c.arm._register_weight(123.456, 'Тест')
            self.assertEqual(history.property("selectedRow"), 2)
            self.click("armPrintButton")
            self.assertEqual(self._read_jobs()[-1][1]["bt_massa"], "123.456")
            self.click("armStopButton")
            self.wait_idle()
            view = self.find("armHistoryTableView")
            for row, expected in enumerate((unit_job, total_job)):
                point = view.mapToScene(QPointF(50, row * 32 + 15)).toPoint()
                QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
                QTest.qWait(50)
                self.assertEqual(history.property("selectedRow"), row)
                self.click("armPrintButton")
                self.assertEqual(self._read_jobs()[-1][1], expected)
                self.assertEqual(len(self._read_jobs()), 6 + row)
                self.assertEqual(c.arm.history.rowCount(), 3)
            original = next(self.inbox_dir.glob("*_total_*.btxml"))
            received = original.rename(original.with_suffix(".received"))
            changed = received.read_bytes().replace(b"777", b"888")
            received.write_bytes(changed)
            self.click("armPrintButton")
            self.assertEqual(self._read_jobs()[-1][1]["Номер партии"], "888")
            received.rename(original.with_suffix(".failed"))
            self.click("armPrintButton")
            self.assertEqual(self._read_jobs()[-1][1]["Номер партии"], "888")
            original.with_suffix(".failed").unlink()
            before = self._read_jobs()
            self.click("armPrintButton")
            self.assertEqual(self._read_jobs(), before)
            self.assertIn("В очереди нет задания", c.arm.status)
            save_creation.assert_not_called()
            self.assertEqual(load_fields.call_count, calls_before_arm)
            self.click("armStartButton")
            self.assertEqual(history.property("selectedRow"), -1)
            self.assertFalse(self.find("armPrintButton").property("enabled"))
            self.click("armTestButton")
            self.assertGreater(c.arm.history.rowCount(), 0)
            self.click("armCloseButton")
            self.assertFalse(c.arm.running)
            self.assertEqual(c.arm.history.rowCount(), 0)
            self.assertFalse(c.arm.canPrintHistory(0))
            self.click("armButton")
            QTest.qWait(100)
            self.assertEqual(c.arm.history.rowCount(), 0)
            self.assertEqual(history.property("selectedRow"), -1)
            self.assertFalse(self.find("armPrintButton").property("enabled"))
            self.assertEqual(c.arm.currentWeight, 0)
            self.assertEqual(c.arm.totalWeight, 0)
            self.click("armTestButton")
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            QTest.qWait(100)
            self.assertEqual(c.arm.history.rowCount(), 0)

    def test_arm_button_disabled_for_total_label(self):
        c = self.app_controller
        total = LabelRecord.from_fields("001", "total.btw", "111", "Итоговая метка", "Итоговая")
        unit = LabelRecord.from_fields("002", "unit.btw", "222", "Штучная метка", "Штучная")
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[total, unit]), \
             patch('qt_controller.load_label_fields', return_value=[]):
            c.start()
            self.wait_idle()
            QTest.qWait(100)
            c.selectLabel(0)
            self.wait_idle()
            self.assertFalse(self.find("armButton").property("enabled"))
            self.assertLess(self.find("armButton").property("opacity"), 0.5)
            c.selectLabel(1)
            self.wait_idle()
            self.assertTrue(self.find("armButton").property("enabled"))
            self.assertEqual(self.find("armButton").property("opacity"), 1.0)

    def test_copy_selected_label_with_fields(self):
        c = self.app_controller
        first = LabelRecord.from_fields("001", "first.btw", "ABC", "Синяя")
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[first]), \
             patch('qt_controller.load_label_fields', return_value=[("Общее", "0001")]), \
             patch('db_connection.save_label_record') as save:
            c.start()
            self.wait_idle()
            c.selectLabel(0)
            self.wait_idle()
            self.assertTrue(self.find("copyLabelButton").property("enabled"))
            self.click("copyLabelButton")
            self.wait_idle()
            self.assertEqual(save.call_count, 1)
            copied = save.call_args.args[1]
            self.assertNotEqual(copied.id, first.id)
            self.assertEqual((copied.operator_number, copied.article, copied.label_name, copied.label_type,
                              copied.label_path), ("001", "ABC", "Синяя", "Штучная", "first.btw"))
            self.assertEqual(dict(save.call_args.kwargs["fields"]),
                             {"date_Expiration": "21", "pieces_entry": "4", "GTIN": "", "Общее": "0001"})
            self.assertEqual(c.labels.rowCount(), 2)
            self.assertEqual(c._selected, copied.id)

    def test_editor_operator_validation_file_and_edit(self):
        c = self.app_controller
        with patch('db_connection.load_operator_numbers', return_value=['001']), \
             patch('db_connection.add_operator_number', return_value=True) as add, \
             patch('db_connection.save_label_record') as save, \
             patch('qt_controller.load_label_fields', return_value=[]):
            self.click("addLabelButton")
            self.wait_idle()
            self.assertTrue(self.find("labelEditor").property("visible"))
            self.click("editorApply")
            self.assertIn("номер", self.find("editorError").property("text"))
            self.click("addOperatorButton")
            self.click("operatorAccept")
            self.assertTrue(self.find("operatorDialog").property("visible"))
            self.click("operatorCancel")
            self.click("addOperatorButton")
            self.find("operatorNumberInput").setProperty("text", " 007 ")
            self.click("operatorAccept")
            self.wait_idle()
            self.assertEqual(add.call_args.args[1], "007")
            self.assertEqual(self.find("operatorCombo").property("displayText"), "007")
            self.click("browseLabelButton")
            form_file = self.find("labelFileDialog")
            self.assertTrue(form_file.property("visible"))
            with tempfile.TemporaryDirectory() as work:
                template = Path(work) / "template.btw"
                template.touch()
                form_file.setProperty("selectedFile", QUrl.fromLocalFile(str(template)))
                self.call("labelFileDialog", "accepted")
                self.call("labelFileDialog", "close")
                self.assertTrue(self.find("editorPath").property("text").endswith("template.btw"))
            self.find("editorArticle").setProperty("text", "12345678901")
            self.click("editorApply")
            self.assertIn("не более 10", self.find("editorError").property("text"))
            self.find("editorArticle").setProperty("text", "0123")
            self.find("editorName").setProperty("text", "Тестовая")
            self.find("editorLabelType").setProperty("currentIndex", -1)
            self.click("editorApply")
            self.assertIn("тип", self.find("editorError").property("text"))
            self.find("editorLabelType").setProperty("currentIndex", 1)
            self.click("editorApply")
            self.wait_idle()
            self.assertEqual(c.labels.rowCount(), 1)
            self.assertEqual(c.labels.data(c.labels.index(0, 3)), "Итоговая")
            record_id = c._selected
            self.click("editLabelButton")
            self.wait_idle()
            self.assertEqual(self.find("editorName").property("text"), "Тестовая")
            self.click("editorCancel")
            self.click("editLabelButton")
            self.wait_idle()
            self.assertEqual(self.find("editorField_0").property("text"), "")
            self.assertEqual(self.find("editorField_1").property("text"), "4")
            self.assertEqual(self.find("editorField_2").property("text"), "21")
            self.find("editorName").setProperty("text", "Обновлённая")
            self.find("editorField_0").setProperty("text", "12345")
            self.call("editorField_0", "textEdited")
            self.click("editorSave")
            self.assertIn("14", self.find("editorError").property("text"))
            self.wait_idle()
            self.find("editorField_0").setProperty("text", "12345678901234")
            self.call("editorField_0", "textEdited")
            self.find("editorField_1").setProperty("text", "7")
            self.call("editorField_1", "textEdited")
            self.click("editorSave")
            self.wait_idle()
            self.assertEqual(save.call_args.args[1].id, record_id)
            self.assertEqual(save.call_args.args[1].label_name, "Обновлённая")
            self.assertIn(("GTIN", "12345678901234"), save.call_args.kwargs["fields"])
            self.assertIn(("pieces_entry", "7"), save.call_args.kwargs["fields"])

    def test_double_click_opens_non_modal_editor(self):
        c = self.app_controller
        first = LabelRecord.from_fields("001", "first.btw", "ABC", "Синяя")
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[first]), \
             patch('qt_controller.load_label_fields', return_value=[("Общее", "0001")]), \
             patch('db_connection.load_operator_numbers', return_value=["001"]):
            c.start()
            self.wait_idle()
            QTest.qWait(100)
            table = self.find("labelsTableView")
            point = table.mapToScene(QPointF(30, 15)).toPoint()
            QTest.mouseDClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            QTest.qWait(100)
            self.wait_idle()
            editor = self.find("labelEditor")
            self.assertTrue(editor.property("visible"))
            self.assertFalse(editor.property("modal"))
            self.assertEqual(self.find("editorName").property("text"), "Синяя")
            self.assertEqual(self.find("editorField_2").property("text"), "0001")
            self.click("editorCancel")

    def preview_png(self):
        image = QImage(24, 16, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(image.save(buffer, "PNG"))
        return bytes(buffer.data())

    def test_preview_uses_selected_record_values_and_discarded_results(self):
        c = self.app_controller
        first = LabelRecord.from_fields("001", "first.btw")
        second = LabelRecord.from_fields("002", "second.btw")
        release = Event()
        started = Event()
        png = self.preview_png()

        def render(path, values):
            if path == first.label_path:
                started.set()
                if not release.wait(5):
                    raise RuntimeError("timeout")
            return png

        with patch('qt_controller.load_label_fields', side_effect=lambda _, row: [('Код', row.operator_number)]), \
             patch('qt_controller.render_label_preview', side_effect=render) as renderer:
            self.assertIn("Выберите", c.previewStatus)
            c._merge_records([first, second])
            self.click("previewToggle")
            QTest.qWait(50)
            c.selectLabel(0)
            for _ in range(120):
                QTest.qWait(8)
                if started.is_set():
                    break
            try:
                self.assertTrue(started.is_set())
                c.selectLabel(1)
                self.assertFalse(c.previewSource)
                QTest.qWait(100)
            finally:
                release.set()
            self.wait_idle()
            self.assertEqual(renderer.call_args_list[-1].args, (second.label_path, [('Код', '002')]))
            self.assertTrue(c.previewSource.startswith('data:image/png;base64,'))
            for _ in range(120):
                QTest.qWait(8)
                if self.find("labelPreviewImage").property("visible"):
                    break
            self.assertTrue(self.find("labelPreviewImage").property("visible"), self.messages)
            QTest.qWait(50)
            preview_image = self.find("labelPreviewImage")
            image_point = preview_image.mapToScene(QPointF(preview_image.width() / 2, preview_image.height() / 2)).toPoint()
            QTest.mouseDClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, image_point)
            QTest.qWait(100)
            fullscreen = self.find("previewFullscreen")
            self.assertTrue(fullscreen.property("visible"))
            self.assertEqual(fullscreen.property("width"), self.window.property("width"))
            self.assertEqual(fullscreen.property("height"), self.window.property("height"))
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            QTest.qWait(100)
            self.assertFalse(fullscreen.property("visible"))
            panel = self.find("previewPanel")
            top = self.find("tablesSplit")
            self.assertGreater(panel.y(), top.y() + top.height())
            height = panel.height()
            seam = top.mapToScene(QPointF(top.width() / 2, top.height() + 4)).toPoint()
            QTest.mousePress(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, seam)
            QTest.mouseMove(self.window, seam - QPointF(0, 60).toPoint(), 60)
            QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, seam - QPointF(0, 60).toPoint())
            self.app.processEvents()
            self.assertGreater(panel.height(), height)
            c.selectLabel(-1)
            self.assertFalse(c.previewSource)

    def test_collapsed_preview_defers_rendering_until_opened(self):
        c = self.app_controller
        first = LabelRecord.from_fields("001", "first.btw")
        second = LabelRecord.from_fields("002", "second.btw")
        started, release = Event(), Event()
        png = self.preview_png()

        def render(path, values):
            if path == first.label_path:
                started.set()
                if not release.wait(5):
                    raise RuntimeError("timeout")
            return png

        with patch('qt_controller.load_label_fields', side_effect=lambda _, row: [('Код', row.operator_number)]), \
             patch('qt_controller.render_label_preview', side_effect=render) as renderer:
            c._merge_records([first, second])
            panel = self.find("previewPanel")
            self.assertFalse(c.previewExpanded)
            collapsed_height = panel.height()
            self.click("previewToggle")
            self.assertTrue(c.previewExpanded)
            self.assertGreater(panel.height(), collapsed_height)
            self.click("previewToggle")
            QTest.qWait(50)
            self.assertFalse(c.previewExpanded)
            self.assertLessEqual(panel.height(), collapsed_height)
            self.click("previewToggle")
            self.assertTrue(c.previewExpanded)
            renderer.assert_not_called()  # No selection.

            c.selectLabel(0)
            try:
                for _ in range(120):
                    QTest.qWait(8)
                    if started.is_set():
                        break
                self.assertTrue(started.is_set())
                c.selectLabel(1)
                for _ in range(120):
                    QTest.qWait(8)
                    if c._queued_preview is not None:
                        break
                self.assertIsNotNone(c._queued_preview)
                self.click("previewToggle")
                self.assertIsNone(c._queued_preview)
                c.selectLabel(0)  # Changing selection while collapsed must not render.
                c.selectLabel(1)
            finally:
                release.set()
            self.wait_idle()
            self.assertFalse(c.previewSource)  # In-flight result was discarded too.
            renderer.assert_called_once_with(first.label_path, [('Код', '001')])

            self.click("previewToggle")
            self.wait_idle()
            self.assertTrue(c.previewExpanded)
            self.assertEqual(renderer.call_count, 2)
            self.assertEqual(renderer.call_args.args, (second.label_path, [('Код', '002')]))
            self.assertTrue(c.previewSource)

    def test_tabs_slide_in_both_directions(self):
        pages = self.find("tabPages")
        content = pages.property("contentItem")
        width = pages.width()
        self.assertAlmostEqual(content.property("contentX"), 0, delta=1)

        def check_transition(start, end):
            intermediate = False
            for _ in range(70):
                QTest.qWait(8)
                x = content.property("contentX")
                if min(start, end) + 2 < x < max(start, end) - 2:
                    intermediate = True
                if abs(x - end) < 1:
                    break
            self.assertTrue(intermediate, (start, end, x))
            self.assertAlmostEqual(x, end, delta=1)

        self.click("connectionTab")
        check_transition(0, width)
        self.click("labelsTab")
        check_transition(width, 0)

    def test_piece_print_dialog_prints_copies_and_clears_pdf(self):
        c = self.app_controller
        unit = LabelRecord.from_fields("001", "unit.btw", "111", "Штучная метка", unit_printer="Принтер 1")
        pdf_unit = LabelRecord.from_fields("002", "pdf.btw", "222", "PDF метка")
        fields = [("bt_massa", "1"), ("bt_shtrih", "250076148904")]
        with patch('qt_controller.load_config', return_value={}), \
             patch('db_connection.load_label_records', return_value=[unit, pdf_unit]), \
             patch('qt_controller.load_label_fields', return_value=fields):
            c.start()
            self.wait_idle()
            QTest.qWait(100)
            c.selectLabel(0)
            self.wait_idle()
            self.assertTrue(self.find("pieceButton").property("enabled"))
            self.assertEqual(self.find("pieceButton").property("text"), "ШТУЧ")
            self.pdf_dir.mkdir()
            (self.pdf_dir / "old.pdf").write_bytes(b"%PDF-1.4")
            self.click("pieceButton")
            QTest.qWait(100)
            dialog = self.find("piecePrintDialog")
            self.assertTrue(dialog.property("visible"))
            self.assertEqual(list(self.pdf_dir.iterdir()), [])
            self.assertFalse(self.find("piecePrintButton").property("enabled"))
            self.find("pieceCountField").setProperty("text", "2")
            self.find("pieceWeightField").setProperty("text", "2.500")
            self.app.processEvents()
            self.assertTrue(self.find("piecePrintButton").property("enabled"))
            self.click("piecePrintButton")
            self.wait_idle()
            jobs = self._read_jobs()
            self.assertEqual(len(jobs), 1)
            name, job = jobs[0]
            self.assertIn("_unit_", name)
            self.assertEqual(job["printer"], "Принтер 1")
            self.assertEqual(job["format"], "unit.btw")
            self.assertEqual(job["bt_massa"], "2.500")
            self.assertEqual(job["bt_shtrih"], "250076102500")
            btxml = self.inbox_dir / (name[:-len(".btxml")] + ".btxml")
            self.assertEqual(ET.parse(btxml).findtext("Command/Print/PrintSetup/IdenticalCopiesOfLabel"), "2")
            self.find("pieceWeightField").setProperty("text", "100.000")
            self.app.processEvents()
            self.click("piecePrintButton")
            self.wait_idle()
            self.assertEqual(len(self._read_jobs()), 1)
            self.assertIn("не помещается", c.consoleText)
            c.selectLabel(1)
            self.wait_idle()
            (self.pdf_dir / "again.pdf").write_bytes(b"%PDF-1.4")
            self.click("pieceCloseButton")
            QTest.qWait(50)
            self.assertFalse(dialog.property("visible"))
            self.assertEqual(list(self.pdf_dir.iterdir()), [])
            self.click("pieceButton")
            QTest.qWait(100)
            self.find("pieceCountField").setProperty("text", "1")
            self.find("pieceWeightField").setProperty("text", "1,234")
            self.app.processEvents()
            self.click("piecePrintButton")
            self.wait_idle()
            jobs = self._read_jobs()
            self.assertEqual(len(jobs), 2)
            name, job = jobs[-1]
            self.assertEqual(job["printer"], "PDF")
            self.assertEqual(job["bt_massa"], "1.234")
            setup = ET.parse(self.inbox_dir / name)
            pdf_path = setup.findtext("Command/Print/PrintSetup/PrintToFileName")
            self.assertTrue(pdf_path)
            self.assertEqual(Path(pdf_path).parent, self.pdf_dir.resolve())
            QTest.keyClick(self.window, Qt.Key.Key_Escape)
            QTest.qWait(100)
            self.assertFalse(dialog.property("visible"))

    def test_offline_start_and_exit(self):
        c = self.app_controller
        with patch('qt_controller.load_config', return_value={}), patch('db_connection.load_label_records', side_effect=OSError('недоступно')):
            c.start()
            self.wait_idle()
            self.assertEqual(c.labels.rowCount(), 0)
            self.assertIn("Ошибка: недоступно", c.consoleText)
            self.assertEqual(self.find("mainTabs").property("currentIndex"), 0)
        self.call("quitItem", "triggered")
        self.assertFalse(self.window.isVisible())


if __name__ == '__main__':
    unittest.main()
