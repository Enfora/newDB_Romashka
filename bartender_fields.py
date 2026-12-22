from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from btw_reader import UnsupportedBtw, read_saved_field_descriptions, read_saved_fields
from label_records import LabelFields


# BarTender.BtSaveOptions.btDoNotSaveChanges
DO_NOT_SAVE = 1
COLORS_24_BIT = 4
RESOLUTION_SCREEN = 0


def _resolve_label_path(label_path: str) -> Path:
    if not label_path.strip():
        raise ValueError("Укажите путь к этикетке.")
    path = Path(label_path.strip()).expanduser().resolve()
    if path.suffix.casefold() != ".btw":
        raise ValueError(f"Ожидался файл BarTender (.btw): {path}")
    if not path.is_file():
        raise FileNotFoundError(f"Файл этикетки не найден: {path}")
    return path


@contextmanager
def _bartender_document(label_path: str, printer_name: str = ""):
    path = _resolve_label_path(label_path)
    try:
        import pythoncom
        import win32process
        from win32com.client import DispatchEx
    except ImportError as error:
        raise RuntimeError("Для чтения файлов BarTender на Windows установите pywin32 из requirements.txt.") from error

    existing_pids = set(win32process.EnumProcesses())
    application = document = None
    owns_application = False
    pythoncom.CoInitialize()
    try:
        application = DispatchEx("BarTender.Application")
        owns_application = application.ProcessId not in existing_pids
        if not owns_application:
            raise RuntimeError("Не удалось запустить отдельный экземпляр BarTender для чтения этикетки.")
        application.Visible = False
        document = application.Formats.Open(str(path), False, printer_name)
        yield document
    except pythoncom.com_error as error:
        details = error.excepinfo
        message = details[2] if details and details[2] else error.strerror
        raise RuntimeError(f"Ошибка BarTender для {path.name}: {message}") from error
    finally:
        if document is not None:
            with suppress(pythoncom.com_error):
                document.Close(DO_NOT_SAVE)
        if owns_application:
            with suppress(pythoncom.com_error):
                application.Quit(DO_NOT_SAVE)
        document = application = None
        pythoncom.CoUninitialize()


def read_label_fields(label_path: str) -> LabelFields:
    """Читает сохранённые поля напрямую; для неподдерживаемых файлов использует COM."""
    path = _resolve_label_path(label_path)
    try:
        return read_saved_fields(path)
    except UnsupportedBtw:
        pass
    with _bartender_document(str(path)) as document:
        return [(str(field.Name), "" if (value := field.Value) is None else str(value))
                for field in document.NamedSubStrings]


def read_label_field_descriptions(label_path: str) -> dict[str, str]:
    """Читает описания именованных полей из файла .btw (или через COM BarTender)."""
    path = _resolve_label_path(label_path)
    try:
        return read_saved_field_descriptions(path)
    except UnsupportedBtw:
        pass
    with _bartender_document(str(path)) as document:
        return {
            str(field.Name): str(getattr(field, "Description", "") or "")
            for field in document.NamedSubStrings
        }


def print_label(label_path: str, values: LabelFields, printer_name: str = "") -> None:
    """Подставляет значения в шаблон и отправляет этикетку на печать через BarTender."""
    with _bartender_document(label_path, printer_name) as document:
        if values:
            available = {str(field.Name) for field in document.NamedSubStrings}
            for name, value in values:
                if name in available:
                    document.SetNamedSubStringValue(name, value)
        document.PrintOut(False, False)


def render_label_preview(label_path: str, values: LabelFields) -> bytes:
    """Подставляет значения в открытый шаблон и экспортирует только изображение."""
    with TemporaryDirectory(prefix="label-preview-") as directory:
        target = Path(directory) / "preview.png"
        with _bartender_document(label_path) as document:
            if values:
                available = {str(field.Name) for field in document.NamedSubStrings}
                for name, value in values:
                    if name in available:
                        document.SetNamedSubStringValue(name, value)
            document.ExportToFile(str(target), "PNG", COLORS_24_BIT, RESOLUTION_SCREEN, DO_NOT_SAVE)
        return target.read_bytes()
