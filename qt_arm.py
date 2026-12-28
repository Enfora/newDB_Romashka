"""Выбор этикеток и команды окна АРМ для AppController."""

from uuid import UUID

from PySide6.QtCore import Slot

from arm import (close_pack, open_arm_form, open_piece_print_form, start_weighing,
                 stop_weighing, test_weight)
from arm_fields import ArmLabelSet, find_total_label
from label_records import SYSTEM_FIELD_DEFAULTS, LabelFields, LabelRecord


class ArmActions:
    def _arm_fields_override(self, record: LabelRecord) -> LabelFields | None:
        if self._fields_key == record.fields_key and self._fields.rows():
            return [(name, value) for name, value, _ in self._fields.rows()]
        if record.fields_key in self._pending_fields:
            return list(self._pending_fields[record.fields_key])
        return None

    def _prepare_arm_labels(self, record: LabelRecord) -> ArmLabelSet:
        unit = self._arm_fields.get(record, self._arm_fields_override(record))
        total_record = find_total_label(self._records.values(), record)
        total = None
        if total_record is not None:
            total = self._arm_fields.get(total_record, self._arm_fields_override(total_record))
        return ArmLabelSet(unit=unit, total=total)

    def _select_arm_record(self, record_id: UUID) -> bool:
        record = self._records.get(record_id)
        if record is None:
            return False
        total_record = find_total_label(self._records.values(), record)
        try:
            labels = self._prepare_arm_labels(record)
        except Exception as error:
            self._log(f"Ошибка загрузки полей этикетки: {error}")
            return False
        self._arm.select_label(record, list(labels.unit.fields))
        if labels.total is not None and total_record is not None:
            self._arm.select_total_label(total_record, list(labels.total.fields))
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
        if self._selected is not None and self._select_arm_record(self._selected):
            open_arm_form(self)

    @Slot()
    def openPiecePrint(self) -> None:
        record = self._records.get(self._selected)
        if record is None:
            return
        if record.label_type.strip().casefold() == "итоговая":
            self._log("Печать штучных этикеток недоступна для итоговой этикетки.")
            return
        if self._select_arm_record(self._selected):
            open_piece_print_form(self)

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
