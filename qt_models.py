from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt


class TableModel(QAbstractTableModel):
    SystemRole = Qt.ItemDataRole.UserRole + 1
    TooltipRole = Qt.ItemDataRole.UserRole + 3
    BoldRowRole = Qt.ItemDataRole.UserRole + 4

    def __init__(self, headings: tuple[str, ...], parent=None) -> None:
        super().__init__(parent)
        self._headings = headings
        self._rows: list[tuple[str, ...]] = []
        self._highlighted_values: set[str] = set()
        self._column_replacements: dict[int, dict[str, str]] = {}
        self._bold_rule: tuple[int, str] | None = None

    def set_highlighted_values(self, values) -> None:
        self._highlighted_values = set(values)

    def set_bold_rule(self, column: int | None, value: str = "") -> None:
        self._bold_rule = None if column is None else (column, value)
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self._headings) - 1))

    def set_column_replacements(self, column: int, replacements: dict[str, str]) -> None:
        self._column_replacements[column] = dict(replacements)
        if self._rows:
            self.dataChanged.emit(self.index(0, column), self.index(len(self._rows) - 1, column),
                                  [Qt.ItemDataRole.DisplayRole, self.TooltipRole])

    def roleNames(self):
        names = dict(super().roleNames())
        names[int(self.SystemRole)] = b"systemField"
        names[int(self.TooltipRole)] = b"cellTooltip"
        names[int(self.BoldRowRole)] = b"boldRow"
        return names

    def replace(self, rows: list[tuple[str, ...]]) -> None:
        if rows != self._rows:
            self.beginResetModel()
            self._rows = rows
            self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._headings)

    def rows(self) -> list[tuple[str, ...]]:
        return list(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            if role == self.SystemRole:
                return self._rows[index.row()][0] in self._highlighted_values
            if role == self.BoldRowRole:
                if self._bold_rule is None:
                    return False
                column, value = self._bold_rule
                return self._rows[index.row()][column] == value
            if role == self.TooltipRole:
                return self._rows[index.row()][index.column()]
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
                value = self._rows[index.row()][index.column()]
                if role == Qt.ItemDataRole.DisplayRole:
                    replacements = self._column_replacements.get(index.column())
                    if replacements and replacements.get(value):
                        return replacements[value]
                return value
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._headings[section]
        return None
