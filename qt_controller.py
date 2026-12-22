import sys
from base64 import b64encode
from collections.abc import Callable
from io import TextIOBase
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from uuid import UUID

from PySide6.QtCore import QLibraryInfo, QObject, Property, QTimer, QUrl, Signal, Slot

from arm import (ArmService, close_pack, open_arm_form, print_total_label, print_unit_label, start_weighing,
                 stop_weighing, test_weight)
from arm_fields import ArmFieldCache, ArmLabelSet, find_total_label
from bartender_fields import read_label_field_descriptions, read_label_fields, render_label_preview
from db_connection import (LABEL_DATABASE, DatabaseOperations, load_config, load_field_descriptions,
                           load_label_fields, save_config, save_field_descriptions, save_ui_preferences)
from label_records import (GTIN_FIELD, GTIN_LENGTH, SYSTEM_FIELD_DEFAULTS, SYSTEM_FIELD_DESCRIPTIONS,
                           SYSTEM_FIELD_NAMES, FieldComparison, LabelFields, LabelRecord, Workstation,
                           compare_label_fields, normalize_label_type, normalize_operator_number,
                           validate_field_value, validate_label_fields, with_system_fields)
from printers import available_printers
from qt_models import TableModel


def available_qt_styles() -> list[str]:
    controls = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.QmlImportsPath)) / "QtQuick" / "Controls"
    candidates = ("Fusion", "FluentWinUI3", "Windows", "Material", "Universal", "Basic", "Imagine")
    return [style for style in candidates if (style != "Windows" or sys.platform == "win32")
            and (controls / style / "qmldir").is_file()]


def startup_qt_style() -> str:
    try:
        style = load_config().get("qt_style")
    except (OSError, ValueError):
        style = None
    return style if style in available_qt_styles() else "Fusion"


class ConsoleStream(TextIOBase):
    def __init__(self) -> None:
        super().__init__()
        self.messages: SimpleQueue[str] = SimpleQueue()

    def write(self, text: str) -> int:
        self.messages.put(text)
        return len(text)


class AppController(QObject):
    stateChanged = Signal()
    configChanged = Signal()
    consoleChanged = Signal()
    previewChanged = Signal()
    previewExpandedChanged = Signal()
    themeChanged = Signal()
    styleChanged = Signal()
    restartRequested = Signal()
    operatorsChanged = Signal()
    operatorAdded = Signal(str)
    workstationsChanged = Signal()
    settingsLoaded = Signal()
    armRequested = Signal()
    editLabelRequested = Signal()
    armLabelsChanged = Signal()
    printersChanged = Signal()

    _defaults = dict(host="localhost", port="5432", dbname="postgres", user="postgres", password="", connect_timeout="5",
                     ip_address="", stability_threshold="5", poll_interval="0.01", zero_threshold="0.02",
                     unit_printer="", total_printer="")

    def __init__(self, active_style: str = "Fusion") -> None:
        super().__init__()
        self._active_style = active_style
        self._qt_style = active_style
        self._styles = available_qt_styles()
        self.stream = ConsoleStream()
        self._database = DatabaseOperations(self.stream.write)
        self._config = dict(self._defaults)
        self._theme = "system"
        self._console = ""
        self._operators: list[str] = []
        self._workstations: list[Workstation] = []
        self._printers: list[str] = []
        self._labels = TableModel(("Место оператора", "Артикул", "Наименование этикетки", "Тип этикетки"), self)
        self._fields = TableModel(("Поле", "Значение", "!"), self)
        self._fields.set_highlighted_values(SYSTEM_FIELD_NAMES)
        self._records: dict[UUID, LabelRecord] = {}
        self._visible: list[UUID] = []
        self._drafts: set[UUID] = set()
        self._persisted: set[UUID] = set()
        self._selected: UUID | None = None
        self._filters = ("", "", "")
        self._fields_key: tuple[UUID, str] | None = None
        self._field_descriptions: dict[str, str] = {}
        self._pending_fields: dict[tuple[UUID, str], LabelFields] = {}
        self._form_record: LabelRecord | None = None
        self._pending_edit_key: tuple[UUID, str] | None = None
        self._updates: SimpleQueue[Callable[[], None]] = SimpleQueue()
        self._field_results: SimpleQueue[Callable[[], None]] = SimpleQueue()
        self._queued_lookup: tuple[LabelRecord, dict, int] | None = None
        self._lookup_generation = 0
        self._queued_definition: tuple[LabelRecord, dict, list[tuple[str, str]], bool] | None = None
        self._db_pending = False
        self._definition_active = False
        self._field_worker_active = False
        self._preview_expanded = False
        self._preview_fields: LabelFields | None = None
        self._preview_lookup_failed = False
        self._preview_source = ""
        self._preview_status = "Выберите этикетку в списке."
        self._preview_generation = 0
        self._preview_worker_active = False
        self._queued_preview: tuple[int, str, LabelFields] | None = None
        self._preview_results: SimpleQueue[tuple[int, bytes | None, str]] = SimpleQueue()
        self._arm_fields = ArmFieldCache(lambda config, record: load_label_fields(config, record))
        self._arm = ArmService(self._log, self._arm_context, self)
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    @Property(QObject, constant=True)
    def labels(self):
        return self._labels

    @Property(QObject, constant=True)
    def fields(self):
        return self._fields

    @Property(QObject, constant=True)
    def arm(self):
        return self._arm

    @Property('QVariantList', notify=armLabelsChanged)
    def armLabels(self):
        items = []
        for record in sorted(self._records.values(),
                             key=lambda item: (item.operator_number.casefold(), item.article.casefold(),
                                               item.label_name.casefold(), item.label_path.casefold())):
            parts = [record.operator_number, record.article, record.label_name]
            display = " — ".join(part for part in parts if part) or record.label_path
            items.append({"id": str(record.id), "display": display})
        return items

    @Property('QVariantMap', notify=configChanged)
    def config(self):
        return dict(self._config)

    @Property('QStringList', notify=printersChanged)
    def printers(self):
        return self._printers

    @Slot(result='QStringList')
    def refreshPrinters(self):
        printers = available_printers()
        if printers != self._printers:
            self._printers = printers
            self.printersChanged.emit()
        return printers

    @Property(str, notify=themeChanged)
    def theme(self):
        return self._theme

    @Property('QStringList', constant=True)
    def qtStyles(self):
        return self._styles

    @Property(str, notify=styleChanged)
    def qtStyle(self):
        return self._qt_style

    @Property(str, notify=consoleChanged)
    def consoleText(self):
        return self._console

    @Property(bool, notify=previewExpandedChanged)
    def previewExpanded(self):
        return self._preview_expanded

    @Slot(bool)
    def setPreviewExpanded(self, expanded: bool) -> None:
        if expanded == self._preview_expanded:
            return
        self._preview_expanded = expanded
        record = self._records.get(self._selected)
        if expanded and record is not None and self._preview_fields is not None:
            self._request_preview(record, self._preview_fields)
        else:
            self._reset_preview(record is not None)
        self.previewExpandedChanged.emit()

    @Property(str, notify=previewChanged)
    def previewSource(self):
        return self._preview_source

    @Property(str, notify=previewChanged)
    def previewStatus(self):
        return self._preview_status

    @Property('QStringList', notify=operatorsChanged)
    def operatorNumbers(self):
        return self._operators

    @Property('QVariantList', notify=workstationsChanged)
    def workstations(self):
        return [
            dict(id="" if item.id is None else str(item.id),
                 operatorNumber=item.operator_number,
                 unitPrinter=item.unit_printer,
                 totalPrinter=item.total_printer,
                 ipAddress=item.ip_address)
            for item in self._workstations
        ]

    @Property(int, notify=stateChanged)
    def selectedRow(self):
        return self._visible.index(self._selected) if self._selected in self._visible else -1

    @Property(bool, notify=stateChanged)
    def selectedPersisted(self):
        return self._selected in self._persisted

    @Property(str, notify=stateChanged)
    def selectedPath(self):
        record = self._records.get(self._selected)
        return record.label_path if record is not None else ""

    @Property(str, notify=stateChanged)
    def selectedLabelType(self):
        record = self._records.get(self._selected)
        return record.label_type if record is not None else ""

    @Property(bool, notify=stateChanged)
    def dbBusy(self):
        return self._db_pending

    @Property(bool, notify=stateChanged)
    def defining(self):
        return self._definition_active

    def _log(self, message: str) -> None:
        self.stream.write(message + "\n")

    @Slot()
    def start(self) -> None:
        try:
            config = load_config()
        except (OSError, ValueError) as error:
            self._log(f"Ошибка чтения настроек: {error}")
        else:
            self._apply_config(config)
            self.loadLabels()

    @staticmethod
    def _display_config_value(value) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    def _apply_config(self, config: dict) -> None:
        self._config = config | {
            key: self._display_config_value(config.get(key, default))
            for key, default in self._defaults.items()
        }
        if "theme" in config:
            self._set_theme(config["theme"])
        style = config.get("qt_style")
        if style in self._styles:
            self._qt_style = style
            self.styleChanged.emit()
        self.configChanged.emit()

    @Slot(str, str)
    def setConfigValue(self, key: str, value: str) -> None:
        if key in self._defaults and self._config.get(key) != value:
            self._config[key] = value
            self.configChanged.emit()

    @Slot(QUrl)
    def importSettings(self, url: QUrl) -> None:
        path = url.toLocalFile()
        if not path:
            return
        try:
            config = load_config(Path(path))
        except (OSError, ValueError) as error:
            self._log(f"Ошибка загрузки настроек: {error}")
        else:
            self._apply_config(config)
            self.settingsLoaded.emit()
            self._log(f"Настройки загружены из {Path(path).name}.")

    @Slot()
    def saveSettings(self) -> None:
        try:
            save_config(self._config | {"theme": self._theme, "qt_style": self._qt_style})
        except (OSError, ValueError) as error:
            self._log(f"Ошибка сохранения настроек: {error}")
        else:
            self._log("Настройки сохранены в db_config.json.")

    def _set_theme(self, theme: str) -> None:
        self._theme = theme if theme in ("system", "light", "dark") else "system"
        self.themeChanged.emit()

    @Slot(str)
    def chooseTheme(self, theme: str) -> None:
        self._set_theme(theme)
        try:
            save_ui_preferences(theme=self._theme)
        except (OSError, ValueError) as error:
            self._log(f"Ошибка сохранения темы: {error}")

    @Slot(str, result=bool)
    def chooseStyle(self, style: str) -> bool:
        if style not in self._styles:
            return False
        try:
            save_ui_preferences(qt_style=style)
        except (OSError, ValueError) as error:
            self._log(f"Ошибка сохранения стиля Qt: {error}")
            return False
        self._qt_style = style
        self.styleChanged.emit()
        if style != self._active_style:
            self._log(f"Стиль Qt {style} будет применён после перезапуска.")
        return style != self._active_style

    @Slot()
    def restart(self) -> None:
        self.restartRequested.emit()

    @Slot(str)
    def databaseCommand(self, action: str) -> None:
        commands = {"test": self._database.test_connection, "create": self._database.create_database,
                    "drop": self._database.delete_database}
        if action in commands:
            self._run_db(commands[action])

    def _run_db(self, action: Callable[[dict], None]) -> None:
        if self._db_pending:
            return
        self._db_pending = True
        self.stateChanged.emit()
        action(dict(self._config))

    @Slot()
    def loadLabels(self) -> None:
        def receive(records: list[LabelRecord]) -> None:
            self._updates.put(lambda: self._merge_records(records))

        self._run_db(lambda config: self._database.load_labels(config, receive))

    def _merge_records(self, records: list[LabelRecord]) -> None:
        workstations: dict[str, Workstation] = {
            item.operator_number: item for item in self._workstations
        }
        for record in records:
            self._persisted.add(record.id)
            if record.id not in self._drafts:
                self._records[record.id] = record
            if record.operator_number not in workstations:
                workstations[record.operator_number] = Workstation(
                    record.operator_number, record.unit_printer, record.total_printer,
                    record.ip_address, id=record.workstation_id,
                )
            self._arm_fields.invalidate(record.id)
            self._arm.invalidate_label(record.id)
        if workstations:
            self._workstations = sorted(workstations.values(), key=lambda item: item.operator_number)
            self._operators = sorted(workstations)
            self.workstationsChanged.emit()
            self.operatorsChanged.emit()
        self._render_labels()
        current = self._records.get(self._selected)
        if current is not None and not self._definition_active:
            self._request_fields(current)

    @Slot(str, str, str)
    def setFilters(self, operator: str, article: str, name: str) -> None:
        self._filters = tuple(text.strip().casefold() for text in (operator, article, name))
        self._render_labels()

    def _render_labels(self) -> None:
        operator, article, name = self._filters
        records = [r for r in self._records.values() if operator in r.operator_number.casefold()
                   and article in r.article.casefold() and name in r.label_name.casefold()]
        self._visible = [r.id for r in records]
        if self._selected not in self._visible:
            self._selected = None
        self._labels.replace([(r.operator_number, r.article, r.label_name, r.label_type)
                              for r in records])
        self._update_selection()
        self.armLabelsChanged.emit()

    @Slot(int)
    def selectLabel(self, row: int) -> None:
        self._selected = self._visible[row] if 0 <= row < len(self._visible) else None
        self._update_selection()

    @Slot(int)
    def editLabel(self, row: int) -> None:
        self.selectLabel(row)
        record = self._records.get(self._selected)
        if record is None:
            return
        if self._fields_key == record.fields_key and self._fields.rows():
            self.editLabelRequested.emit()
        else:
            self._pending_edit_key = record.fields_key

    def _update_selection(self) -> None:
        record = self._records.get(self._selected)
        key = record.fields_key if record else None
        if key != self._fields_key:
            self._fields_key = key
            self._field_descriptions = {}
            self._fields.set_column_replacements(0, {})
            self._fields.replace([])
            self._preview_fields = None
            self._preview_lookup_failed = False
            self._reset_preview(record is not None)
            self._request_fields(record)
        self.stateChanged.emit()

    @Slot(bool, result='QVariantMap')
    def prepareEditor(self, edit: bool):
        self._form_record = self._records.get(self._selected) if edit else None
        record = self._form_record
        self._run_db(lambda cfg: self._database.load_operators(cfg, self._receive_operators))
        fields = []
        if edit and record is not None:
            rows = self._fields.rows() if self._fields_key == record.fields_key else []
            if not rows:
                rows = [(name, value, "") for name, value in SYSTEM_FIELD_DEFAULTS]
            rows = self._sorted_field_rows(rows)
            fields = [dict(name=name, value=value, system=name in SYSTEM_FIELD_NAMES,
                           description=self._field_descriptions.get(name, ""),
                           maxLength=GTIN_LENGTH if name.casefold() == GTIN_FIELD.casefold() else -1)
                      for name, value, _ in rows]
        return dict(operatorNumber=record.operator_number if record else "", article=record.article if record else "",
                    labelName=record.label_name if record else "", labelPath=record.label_path if record else "",
                    labelType=record.label_type if record else "",
                    unitPrinter=record.unit_printer if record else "",
                    totalPrinter=record.total_printer if record else "", fields=fields)

    def _receive_operators(self, numbers: list[str]) -> None:
        def finish() -> None:
            self._operators = numbers
            self.operatorsChanged.emit()
        self._updates.put(finish)

    @Slot(str, result=str)
    def addOperator(self, value: str) -> str:
        if self.dbBusy:
            return "Дождитесь окончания операции с базой данных."
        try:
            number = normalize_operator_number(value)
        except ValueError as error:
            return str(error)

        def receive(saved: str) -> None:
            def finish() -> None:
                self._operators = sorted(set(self._operators) | {saved})
                if not any(ws.operator_number == saved for ws in self._workstations):
                    self._workstations.append(Workstation(saved))
                    self._workstations.sort(key=lambda item: item.operator_number)
                self.operatorsChanged.emit()
                self.workstationsChanged.emit()
                self.operatorAdded.emit(saved)
            self._updates.put(finish)

        self._run_db(lambda config: self._database.add_operator(config, number, receive))
        return ""

    @Slot()
    def loadWorkstations(self) -> None:
        def receive(workstations: list[Workstation]) -> None:
            self._updates.put(lambda: self._apply_workstations(workstations))

        self._run_db(lambda config: self._database.load_workstations(config, receive))

    def _apply_workstations(self, workstations: list[Workstation]) -> None:
        self._workstations = list(workstations)
        by_number = {item.operator_number: item for item in self._workstations}
        for record_id, record in list(self._records.items()):
            item = by_number.get(record.operator_number)
            if item is None:
                continue
            self._records[record_id] = LabelRecord(
                record.operator_number, record.label_path, id=record.id, article=record.article,
                label_name=record.label_name, label_type=record.label_type,
                unit_printer=item.unit_printer, total_printer=item.total_printer,
                ip_address=item.ip_address, workstation_id=item.id,
            )
            self._arm_fields.invalidate(record.id)
            self._arm.invalidate_label(record.id)
        self._operators = sorted(by_number)
        self.operatorsChanged.emit()
        self.workstationsChanged.emit()
        self._render_labels()
        self.stateChanged.emit()

    @Slot(str, result='QVariantMap')
    def prepareWorkstation(self, workstation_id: str) -> dict:
        item = next((ws for ws in self._workstations if str(ws.id) == str(workstation_id)), None)
        if item is None:
            return dict(id="", operatorNumber="", unitPrinter="", totalPrinter="", ipAddress="")
        return dict(id="" if item.id is None else str(item.id), operatorNumber=item.operator_number,
                    unitPrinter=item.unit_printer, totalPrinter=item.total_printer,
                    ipAddress=item.ip_address)

    @Slot(str, str, str, str, str, result=str)
    def saveWorkstation(self, workstation_id: str, number: str, unit_printer: str, total_printer: str,
                        ip_address: str) -> str:
        if self.dbBusy:
            return "Дождитесь окончания операции с базой данных."
        try:
            numeric_id = int(workstation_id) if str(workstation_id).strip() else None
        except ValueError:
            return "Некорректный идентификатор рабочего места."
        try:
            workstation = Workstation.from_fields(number, unit_printer, total_printer, ip_address,
                                                  workstation_id=numeric_id)
        except ValueError as error:
            return str(error)
        duplicate = next((ws for ws in self._workstations
                          if ws.operator_number == workstation.operator_number
                          and ws.id != workstation.id), None)
        if duplicate is not None:
            return f"Рабочее место с номером {workstation.operator_number!r} уже существует."

        def receive(saved: Workstation) -> None:
            self._updates.put(lambda: self._apply_saved_workstation(saved))

        self._run_db(lambda config: self._database.save_workstation(config, workstation, receive))
        return ""

    def _apply_saved_workstation(self, saved: Workstation) -> None:
        previous = next((ws for ws in self._workstations if ws.id == saved.id), None)
        old_number = previous.operator_number if previous is not None else saved.operator_number
        self._workstations = [ws for ws in self._workstations if ws.id != saved.id]
        self._workstations.append(saved)
        self._workstations.sort(key=lambda item: item.operator_number)
        for record_id, record in list(self._records.items()):
            if record.operator_number in (old_number, saved.operator_number):
                self._records[record_id] = LabelRecord(
                    saved.operator_number, record.label_path, id=record.id, article=record.article,
                    label_name=record.label_name, label_type=record.label_type,
                    unit_printer=saved.unit_printer, total_printer=saved.total_printer,
                    ip_address=saved.ip_address, workstation_id=saved.id,
                )
                self._arm_fields.invalidate(record.id)
                self._arm.invalidate_label(record.id)
        self._operators = sorted({item.operator_number for item in self._workstations})
        self.operatorsChanged.emit()
        self.workstationsChanged.emit()
        self._render_labels()
        self.stateChanged.emit()

    @Slot(str, result=str)
    def deleteWorkstation(self, workstation_id: str) -> str:
        if self.dbBusy:
            return "Дождитесь окончания операции с базой данных."
        try:
            numeric_id = int(workstation_id)
        except (TypeError, ValueError):
            return "Некорректный идентификатор рабочего места."
        item = next((ws for ws in self._workstations if ws.id == numeric_id), None)
        if item is None:
            return "Рабочее место не найдено."
        if any(record.operator_number == item.operator_number for record in self._records.values()):
            return "Нельзя удалить рабочее место: к нему привязаны этикетки."

        def receive(deleted_id: int) -> None:
            def finish() -> None:
                self._workstations = [ws for ws in self._workstations if ws.id != deleted_id]
                self._operators = sorted({ws.operator_number for ws in self._workstations})
                self.operatorsChanged.emit()
                self.workstationsChanged.emit()
                self.stateChanged.emit()
            self._updates.put(finish)

        self._run_db(lambda config: self._database.delete_workstation(config, numeric_id, receive))
        return ""

    @staticmethod
    def _parse_editor_fields(fields) -> LabelFields:
        result: LabelFields = []
        seen: set[str] = set()
        for item in fields or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", ""))
            if not name or name in seen:
                continue
            seen.add(name)
            result.append((name, str(item.get("value", ""))))
        return result

    @Slot(str, str, str, str, bool, result=str)
    def submitEditor(self, number: str, article: str, name: str, path: str, save: bool) -> str:
        label_type = self._form_record.label_type if self._form_record else "Штучная"
        return self._submit_editor(number, article, name, path, label_type, save, None)

    @Slot(str, str, str, str, bool, "QVariantList", result=str)
    def submitEditorWithFields(self, number: str, article: str, name: str, path: str, save: bool,
                               fields) -> str:
        label_type = self._form_record.label_type if self._form_record else "Штучная"
        return self._submit_editor(number, article, name, path, label_type, save, fields)

    @Slot(str, str, str, str, str, bool, "QVariantList", result=str)
    def submitEditorFull(self, number: str, article: str, name: str, path: str, label_type: str, save: bool,
                         fields) -> str:
        return self._submit_editor(number, article, name, path, label_type, save, fields)

    @staticmethod
    def _is_article_field(name: str) -> bool:
        normalized = name.strip().casefold()
        return normalized in ("article", "артикул") or "article" in normalized or "артикул" in normalized

    @classmethod
    def _sync_article_fields(cls, fields: LabelFields, old_article: str, new_article: str) -> LabelFields:
        if not old_article or old_article == new_article:
            return fields
        return [
            (name, value if name in SYSTEM_FIELD_NAMES else
             (new_article if cls._is_article_field(name) or value == old_article else value))
            for name, value in fields
        ]

    def _find_workstation(self, number: str) -> Workstation | None:
        return next((item for item in self._workstations if item.operator_number == number), None)

    def _submit_editor(self, number: str, article: str, name: str, path: str, label_type: str, save: bool,
                       fields) -> str:
        if save and (self.dbBusy or self.defining):
            return "Дождитесь окончания текущей операции."
        try:
            record = LabelRecord.from_fields(number, path, article, name, label_type,
                                             record_id=self._form_record.id if self._form_record else None)
        except ValueError as error:
            return str(error)
        workstation = self._find_workstation(record.operator_number)
        if workstation is not None:
            record = LabelRecord(
                record.operator_number, record.label_path, id=record.id, article=record.article,
                label_name=record.label_name, label_type=record.label_type,
                unit_printer=workstation.unit_printer, total_printer=workstation.total_printer,
                ip_address=workstation.ip_address, workstation_id=workstation.id,
            )
        previous = self._records.get(record.id)
        old_article = previous.article if previous is not None else ""
        editor_fields = self._parse_editor_fields(fields)
        if editor_fields:
            try:
                editor_fields = validate_label_fields(editor_fields)
            except ValueError as error:
                return str(error)
            editor_fields = self._sync_article_fields(editor_fields, old_article, record.article)
            self._pending_fields[record.fields_key] = editor_fields
        elif old_article and old_article != record.article and self._fields_key == record.fields_key:
            current_fields = [(row_name, row_value) for row_name, row_value, _ in self._fields.rows()]
            synced = self._sync_article_fields(current_fields, old_article, record.article)
            if synced != current_fields:
                self._pending_fields[record.fields_key] = synced
                editor_fields = synced
        if self._records.get(record.id) != record:
            self._drafts.add(record.id)
        self._records[record.id] = record
        self._selected = record.id
        self._render_labels()
        if editor_fields and self._fields_key == record.fields_key:
            rows = [(field_name, field_value, "") for field_name, field_value in editor_fields]
            self._fields.replace(self._sorted_field_rows(rows))
            self._request_preview(record, self._preview_label_fields(editor_fields))
        self._invalidate_arm_label(record.id)
        if save:
            self._save_label(record)
        return ""

    @Slot()
    def saveSelected(self) -> None:
        record = self._records.get(self._selected)
        if record and not self.dbBusy and not self.defining:
            self._save_label(record)

    @staticmethod
    def _preview_label_fields(fields: LabelFields) -> LabelFields:
        return [(name, value) for name, value in fields if name not in SYSTEM_FIELD_NAMES]

    @staticmethod
    def _display_field_rows(template: LabelFields | None, saved: LabelFields) -> FieldComparison:
        saved_values = dict(saved)
        saved_main = [(name, value) for name, value in saved if name not in SYSTEM_FIELD_NAMES]
        if template is None:
            rows = [(name, value, "") for name, value in saved_main]
            template_values = {}
        else:
            template_main = [(name, value) for name, value in template if name not in SYSTEM_FIELD_NAMES]
            rows = compare_label_fields(template_main, saved_main)
            template_values = dict(template)
        for name, default in SYSTEM_FIELD_DEFAULTS:
            rows.append((name, template_values.get(name, saved_values.get(name, default)), ""))
        return rows

    def _save_label(self, record: LabelRecord) -> None:
        fields = self._pending_fields.get(record.fields_key)

        def finish(saved: LabelRecord) -> None:
            self._persisted.add(saved.id)
            if self._records.get(saved.id) == saved:
                self._drafts.discard(saved.id)
            if fields is not None and self._pending_fields.get(saved.fields_key) is fields:
                self._pending_fields.pop(saved.fields_key)
                if self._fields_key == saved.fields_key:
                    self._request_fields(None)  # Не показываем ответ запроса, сделанного до записи.
                    self._show_fields(saved, [(name, value, "") for name, value in fields])
            self.stateChanged.emit()

        self._run_db(lambda cfg: self._database.save_label(
            cfg, record, lambda saved: self._updates.put(lambda: finish(saved)), fields=fields))

    @Slot(int, str, result=str)
    def saveFieldValue(self, row: int, value: str) -> str:
        record = self._records.get(self._selected)
        if record is None:
            return "Этикетка не выбрана."
        if self.dbBusy or self.defining:
            message = "Дождитесь окончания операции."
            self._log(message)
            return message
        rows = self._fields.rows()
        if not 0 <= row < len(rows):
            return ""
        name, old_value, _ = rows[row]
        try:
            value = validate_field_value(name, value)
        except ValueError as error:
            self._log(str(error))
            return str(error)
        if value == old_value:
            return ""
        fields = [(row_name, value if index == row else row_value)
                  for index, (row_name, row_value, _) in enumerate(rows)]
        key = record.fields_key

        def finish(saved: LabelRecord) -> None:
            self._persisted.add(saved.id)
            if self._records.get(saved.id) == saved:
                self._drafts.discard(saved.id)
            if self._fields_key == key:
                self._pending_fields.pop(key, None)
                rows = [(field_name, field_value, "") for field_name, field_value in fields]
                self._fields.replace(self._sorted_field_rows(rows))
                self._request_preview(saved, self._preview_label_fields(fields))
            self._invalidate_arm_label(saved.id)
            self.stateChanged.emit()

        self._run_db(lambda cfg: self._database.save_label(
            cfg, record, lambda saved: self._updates.put(lambda: finish(saved)), fields=fields))
        return ""

    @Slot()
    def copySelected(self) -> None:
        record = self._records.get(self._selected)
        if record is None or self.dbBusy or self.defining:
            return
        fields = self._pending_fields.get(record.fields_key)
        if fields is None and self._fields_key == record.fields_key and self._fields.rows():
            fields = [(name, value) for name, value, _ in self._fields.rows()]
        if fields is not None:
            fields = with_system_fields(fields)
        copied = LabelRecord.from_fields(record.operator_number, record.label_path, record.article, record.label_name,
                                         record.label_type, unit_printer=record.unit_printer,
                                         total_printer=record.total_printer)

        def finish() -> None:
            self._records[copied.id] = copied
            self._persisted.add(copied.id)
            self._drafts.discard(copied.id)
            self._pending_fields.pop(copied.fields_key, None)
            self._selected = copied.id
            self._render_labels()
            self.stateChanged.emit()

        self._run_db(lambda cfg: self._database.copy_label(
            cfg, record, copied, lambda saved: self._updates.put(lambda: finish()), fields=fields))

    @Slot()
    def deleteSelected(self) -> None:
        record_id = self._selected
        if record_id is None or self.dbBusy or self.defining:
            return

        def finish() -> None:
            self._records.pop(record_id, None)
            self._drafts.discard(record_id)
            self._persisted.discard(record_id)
            for key in list(self._pending_fields):
                if key[0] == record_id:
                    del self._pending_fields[key]
            self._arm_fields.invalidate(record_id)
            self._arm.forget_label(record_id)
            self._render_labels()

        if record_id in self._persisted:
            self._run_db(lambda cfg: self._database.delete_label(cfg, record_id, lambda: self._updates.put(finish)))
        else:
            finish()

    def _arm_fields_override(self, record: LabelRecord) -> LabelFields | None:
        if self._fields_key == record.fields_key and self._fields.rows():
            return [(name, value) for name, value, _ in self._fields.rows()]
        if record.fields_key in self._pending_fields:
            return list(self._pending_fields[record.fields_key])
        return None

    def _prepare_arm_labels(self, record: LabelRecord, config: dict) -> ArmLabelSet:
        unit = self._arm_fields.get(record, config, self._arm_fields_override(record))
        total_record = find_total_label(self._records.values(), record)
        total = None
        if total_record is not None:
            total = self._arm_fields.get(total_record, config, self._arm_fields_override(total_record))
        return ArmLabelSet(unit=unit, total=total)

    def _select_arm_record(self, record_id: UUID) -> bool:
        record = self._records.get(record_id)
        if record is None:
            return False
        total_record = find_total_label(self._records.values(), record)
        total_id = "" if total_record is None else str(total_record.id)
        cached = (self._arm_fields.has(record)
                  and (total_record is None or self._arm_fields.has(total_record)))
        if cached and self._arm.totalLabelId == total_id and self._arm.select_cached(record_id):
            return True
        config = dict(self._config)
        try:
            labels = self._prepare_arm_labels(record, config)
        except Exception as error:
            self._log(f"Ошибка загрузки полей этикетки: {error}")
            return False
        self._arm.select_label(record, list(labels.unit.fields), config)
        if labels.total is not None and total_record is not None:
            self._arm.select_total_label(total_record, list(labels.total.fields), config)
        else:
            self._arm.clear_total_label()
        return True

    def _ensure_arm_label(self) -> bool:
        if self._arm.selectedLabelId:
            return True
        if self._selected is not None:
            return self._select_arm_record(self._selected)
        return False

    def _invalidate_arm_label(self, record_id: UUID) -> None:
        total_was_selected = self._arm.totalLabelId == str(record_id)
        self._arm_fields.invalidate(record_id)
        self._arm.invalidate_label(record_id)
        if self._arm.running:
            return
        if self._arm.selectedLabelId == str(record_id):
            self._select_arm_record(record_id)
        elif total_was_selected and self._arm.selectedLabelId:
            try:
                self._select_arm_record(UUID(self._arm.selectedLabelId))
            except ValueError:
                pass

    @Slot()
    def openArm(self) -> None:
        # Поля читаются из базы один раз на открытие АРМ; дальше меняется только вес.
        try:
            self._arm_fields.clear()
            if self._selected is not None:
                self._select_arm_record(self._selected)
        except Exception as error:
            self._log(f"Ошибка подготовки АРМ: {error}")
        open_arm_form(self)

    @Slot(str)
    def armSelectLabel(self, label_id: str) -> None:
        try:
            record_id = UUID(label_id)
        except (TypeError, ValueError):
            return
        self._select_arm_record(record_id)

    @Slot()
    def armStart(self) -> None:
        if self._ensure_arm_label():
            start_weighing(self)

    @Slot()
    def armStop(self) -> None:
        stop_weighing(self)

    @Slot()
    def armClosePack(self) -> None:
        close_pack(self)

    @Slot()
    def armTest(self) -> None:
        if self._ensure_arm_label():
            test_weight(self)

    @Slot()
    def armPrintUnit(self) -> None:
        if self._ensure_arm_label():
            print_unit_label(self)

    @Slot()
    def armPrintTotal(self) -> None:
        if self._ensure_arm_label():
            print_total_label(self)

    def _arm_context(self) -> dict:
        defaults = dict(SYSTEM_FIELD_DEFAULTS)
        values = {name: value for name, value, _ in self._fields.rows()}
        record = self._records.get(self._selected)
        return {
            "pieces_entry": values.get("pieces_entry", defaults["pieces_entry"]),
            "date_Expiration": values.get("date_Expiration", defaults["date_Expiration"]),
            "article": record.article if record else "",
            "label_name": record.label_name if record else "",
        }

    @Slot(QUrl, result=str)
    def localPath(self, url: QUrl) -> str:
        return url.toLocalFile()

    @Slot()
    def defineFields(self) -> None:
        self._start_definition(read_values=False)

    @Slot()
    def defineFieldsWithValues(self) -> None:
        self._start_definition(read_values=True)

    def _start_definition(self, read_values: bool) -> None:
        record = self._records.get(self._selected)
        if record is None or self.dbBusy or self.defining:
            return
        self._definition_active = True
        self.stateChanged.emit()
        self._request_fields(None)
        current_values = ([(name, value) for name, value, _ in self._fields.rows()]
                          if self._fields_key == record.fields_key else [])
        self._queued_definition = (record, dict(self._config), current_values, read_values)
        self._start_next_field_job()

    def _request_fields(self, record: LabelRecord | None) -> None:
        self._lookup_generation += 1
        self._queued_lookup = (record, dict(self._config), self._lookup_generation) if record else None
        self._start_next_field_job()

    def _start_next_field_job(self) -> None:
        if self._field_worker_active:
            return
        if self._queued_definition is not None:
            request, self._queued_definition = self._queued_definition, None
            target = self._compare_fields
        elif self._queued_lookup is not None:
            request, self._queued_lookup = self._queued_lookup, None
            target = self._lookup_fields
        else:
            return
        self._field_worker_active = True
        Thread(target=target, args=request, daemon=True).start()

    def _sorted_field_rows(self, rows: FieldComparison) -> FieldComparison:
        return sorted(rows, key=lambda row: (
            (self._field_descriptions.get(row[0]) or row[0]).casefold(), row[0].casefold()))

    def _show_fields(self, record: LabelRecord, rows: FieldComparison) -> None:
        if self._fields_key == record.fields_key:
            self._fields.replace(self._sorted_field_rows(rows))

    def _lookup_fields(self, record: LabelRecord, config: dict, generation: int) -> None:
        try:
            fields = load_label_fields(config, record)
        except Exception as error:
            self._log(f"Ошибка загрузки сохранённых полей: {error}")
            self._field_results.put(lambda: self._preview_fields_unavailable(record, generation))
            return
        stored_descriptions = getattr(fields, "descriptions", {})
        if not stored_descriptions:
            try:
                file_descriptions = read_label_field_descriptions(record.label_path)
            except Exception:
                file_descriptions = None
            if file_descriptions:
                stored_descriptions = file_descriptions
                try:
                    save_field_descriptions(config, record.label_path, stored_descriptions)
                except Exception as error:
                    self._log(f"Ошибка сохранения описаний полей: {error}")
        descriptions = dict(SYSTEM_FIELD_DESCRIPTIONS)
        descriptions.update(stored_descriptions)

        def finish() -> None:
            if generation != self._lookup_generation:
                return
            if self._fields_key == record.fields_key:
                self._field_descriptions = descriptions
                self._fields.set_column_replacements(0, descriptions)
            template = self._pending_fields.get(record.fields_key)
            rows = self._display_field_rows(template, fields)
            self._show_fields(record, rows)
            preview_fields = fields if template is None else template
            self._request_preview(record, self._preview_label_fields(preview_fields))
            if self._pending_edit_key == record.fields_key and self._fields_key == record.fields_key:
                self._pending_edit_key = None
                self.editLabelRequested.emit()
        self._field_results.put(finish)

    def _compare_fields(self, record: LabelRecord, config: dict,
                        current_values: list[tuple[str, str]] | None = None,
                        read_values: bool = False) -> None:
        self._log(f"Читаю поля{' и значения' if read_values else ''} BarTender: {record.label_path}")
        try:
            template_fields = read_label_fields(record.label_path)
            saved = load_label_fields(config, record)
        except Exception as error:
            self._log(f"Ошибка сравнения полей: {error}")
            self._field_results.put(lambda: self._finish_definition(record))
            return
        descriptions: dict[str, str] = {}
        descriptions_read = False
        try:
            descriptions = read_label_field_descriptions(record.label_path)
            descriptions_read = True
        except Exception:
            descriptions = {}
        merged_descriptions = dict(SYSTEM_FIELD_DESCRIPTIONS)
        merged_descriptions.update(getattr(saved, "descriptions", {}))
        merged_descriptions.update(descriptions)
        if descriptions_read:
            try:
                save_field_descriptions(config, record.label_path, descriptions)
            except Exception as error:
                self._log(f"Ошибка сохранения описаний полей: {error}")
        saved_values = dict(saved)
        existing_values = dict(saved_values)
        existing_values.update(dict(current_values or []))
        saved_with_system = with_system_fields(saved)
        saved_main = [(name, value) for name, value in saved_with_system if name not in SYSTEM_FIELD_NAMES]
        saved_names = {name for name, _ in saved_main}
        template_names = [name for name, _ in template_fields]
        rows: FieldComparison = []
        field_values: LabelFields = []
        for name, template_value in template_fields:
            if name in SYSTEM_FIELD_NAMES:
                continue
            value = template_value if read_values else existing_values.get(name, "")
            field_values.append((name, value))
            rows.append((name, value, "" if name in saved_names else "!"))
        for name, value in saved_main:
            if name not in template_names:
                rows.append((name, existing_values.get(name, value), "!"))
        for name, default in SYSTEM_FIELD_DEFAULTS:
            rows.append((name, existing_values.get(name, default), ""))
        fields = with_system_fields(field_values, source=list(existing_values.items()))
        differences = sum(status == "!" for _, _, status in rows)
        self._log(f"ОК: полей в BarTender: {len(template_fields)}, в базе: {len(saved)}, несовпадений: {differences}.")

        def finish() -> None:
            if self._fields_key == record.fields_key:
                self._field_descriptions = merged_descriptions
                self._fields.set_column_replacements(0, merged_descriptions)
            if fields != saved_with_system:
                self._pending_fields[record.fields_key] = fields
            else:
                self._pending_fields.pop(record.fields_key, None)
            self._show_fields(record, rows)
            self._request_preview(record, self._preview_label_fields(fields))
            self._invalidate_arm_label(record.id)
            self._finish_definition()
        self._field_results.put(finish)

    def _finish_definition(self, failed: LabelRecord | None = None) -> None:
        self._definition_active = False
        self.stateChanged.emit()
        if failed is not None and failed.fields_key == self._fields_key and self._preview_fields is None:
            self._request_fields(failed)

    def _reset_preview(self, selected: bool) -> None:
        self._preview_generation += 1
        self._queued_preview = None
        self._preview_source = ""
        if not self._preview_expanded:
            self._preview_status = ""
        elif not selected:
            self._preview_status = "Выберите этикетку в списке."
        elif self._preview_lookup_failed:
            self._preview_status = "Не удалось загрузить данные для предпросмотра. Подробности — в консоли."
        else:
            self._preview_status = "Формирую предпросмотр…"
        self.previewChanged.emit()

    def _preview_fields_unavailable(self, record: LabelRecord, generation: int) -> None:
        if generation == self._lookup_generation and self._fields_key == record.fields_key:
            self._preview_fields = None
            self._preview_lookup_failed = True
            self._reset_preview(True)
            if self._pending_edit_key == record.fields_key:
                self._pending_edit_key = None
                self.editLabelRequested.emit()

    def _request_preview(self, record: LabelRecord, fields: LabelFields) -> None:
        if self._fields_key != record.fields_key:
            return
        self._preview_fields = list(fields)
        self._preview_lookup_failed = False
        if not self._preview_expanded:
            return
        self._reset_preview(True)
        self._queued_preview = (self._preview_generation, record.label_path, self._preview_fields)
        self._start_next_preview()

    def _start_next_preview(self) -> None:
        if self._preview_worker_active or self._queued_preview is None:
            return
        request, self._queued_preview = self._queued_preview, None
        self._preview_worker_active = True
        Thread(target=self._render_preview, args=request, daemon=True).start()

    def _render_preview(self, generation: int, path: str, fields: LabelFields) -> None:
        try:
            image = render_label_preview(path, fields)
        except Exception as error:
            self._preview_results.put((generation, None, str(error)))
        else:
            self._preview_results.put((generation, image, ""))

    def _poll_preview(self) -> None:
        try:
            generation, image, error = self._preview_results.get_nowait()
        except Empty:
            return
        self._preview_worker_active = False
        if generation == self._preview_generation:
            if image is not None:
                self._preview_source = "data:image/png;base64," + b64encode(image).decode("ascii")
                self._preview_status = ""
            else:
                self._preview_status = "Не удалось сформировать предпросмотр. Подробности — в консоли."
                self._log(f"Ошибка предпросмотра BarTender: {error}")
            self.previewChanged.emit()
        self._start_next_preview()

    def _poll(self) -> None:
        messages = []
        while True:
            try:
                messages.append(self.stream.messages.get_nowait())
            except Empty:
                break
        if messages:
            self._console = (self._console + "".join(messages))[-120_000:]
            self.consoleChanged.emit()
        if self._db_pending and not self._database.busy:
            self._db_pending = False
            while True:
                try:
                    update = self._updates.get_nowait()
                except Empty:
                    break
                update()
            self.stateChanged.emit()
        try:
            finish = self._field_results.get_nowait()
        except Empty:
            pass
        else:
            self._field_worker_active = False
            finish()
            self._start_next_field_job()
        self._poll_preview()
