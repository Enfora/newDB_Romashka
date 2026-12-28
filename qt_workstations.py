"""Обработка команд редактора рабочих мест и операторов."""

from PySide6.QtCore import Slot

from label_records import LabelRecord, Workstation, normalize_operator_number


class WorkstationActions:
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
