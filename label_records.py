import ipaddress
from dataclasses import dataclass, field
from uuid import UUID, uuid4


ARTICLE_MAX_LENGTH = 10
GTIN_FIELD = "GTIN"
GTIN_LENGTH = 14
LABEL_TYPES = ("Штучная", "Итоговая")
LabelFields = list[tuple[str, str]]
FieldComparison = list[tuple[str, str, str]]

# Системные поля этикетки (имена и значения по умолчанию как в Miniv3).
SYSTEM_FIELD_DEFAULTS: tuple[tuple[str, str], ...] = (
    ("pieces_entry", "4"),
    ("date_Expiration", "21"),
    (GTIN_FIELD, ""),
)
SYSTEM_FIELD_NAMES = tuple(name for name, _ in SYSTEM_FIELD_DEFAULTS)
SYSTEM_FIELD_DESCRIPTIONS = {
    "pieces_entry": "Количество штук в пачке",
    "date_Expiration": "Срок годности в днях",
    GTIN_FIELD: f"GTIN ({GTIN_LENGTH} символов)",
}


def normalize_gtin(value) -> str:
    """Проверяет GTIN: пустое значение или ровно 14 цифр."""
    text = "" if value is None else str(value).strip()
    if text and (len(text) != GTIN_LENGTH or not text.isdigit()):
        raise ValueError(f"GTIN должен содержать {GTIN_LENGTH} цифр.")
    return text


def validate_field_value(name: str, value) -> str:
    text = "" if value is None else str(value)
    if str(name).strip().casefold() == GTIN_FIELD.casefold():
        return normalize_gtin(text)
    return text


def validate_label_fields(fields: LabelFields) -> LabelFields:
    return [(str(name), validate_field_value(str(name), value)) for name, value in fields]


def with_system_fields(fields: LabelFields, source: LabelFields | None = None) -> LabelFields:
    result = list(fields)
    names = {name for name, _ in fields}
    values = dict(source or ())
    for name, default in SYSTEM_FIELD_DEFAULTS:
        if name not in names:
            result.append((name, values.get(name, default)))
    return result


def compare_label_fields(template: LabelFields, saved: LabelFields) -> FieldComparison:
    template_names = {name for name, _ in template}
    saved_names = {name for name, _ in saved}
    return [
        (name, value, "" if name in saved_names else "!") for name, value in template
    ] + [(name, value, "!") for name, value in saved if name not in template_names]


def normalize_label_type(value: str) -> str:
    text = str(value or "").strip()
    for item in LABEL_TYPES:
        if text.casefold() == item.casefold():
            return item
    raise ValueError("Укажите тип этикетки: Штучная или Итоговая.")


def normalize_operator_number(value: str) -> str:
    number = value.strip()
    if not number:
        raise ValueError("Укажите номер оператора.")
    return number


@dataclass(frozen=True)
class LabelRecord:
    operator_number: str
    label_path: str
    id: UUID = field(default_factory=uuid4)
    article: str = ""
    label_name: str = ""
    label_type: str = "Штучная"
    # Снимок настроек рабочего места для выполнения АРМ (в БД хранится ссылка
    # на таблицу workstations, а не эти поля).
    unit_printer: str = ""
    total_printer: str = ""
    ip_address: str = ""
    workstation_id: int | None = None

    @property
    def fields_key(self) -> tuple[UUID, str]:
        return self.id, self.label_path

    @classmethod
    def from_fields(
        cls, operator_number: str, label_path: str, article: str = "", label_name: str = "",
        label_type: str = "Штучная", *, record_id: UUID | None = None,
        unit_printer: str = "", total_printer: str = "", ip_address: str = "",
        workstation_id: int | None = None
    ) -> "LabelRecord":
        operator_number = normalize_operator_number(operator_number)
        label_path = label_path.strip()
        article = article.strip()
        if len(article) > ARTICLE_MAX_LENGTH:
            raise ValueError(f"Артикул должен содержать не более {ARTICLE_MAX_LENGTH} символов.")
        if not label_path:
            raise ValueError("Укажите путь к этикетке.")
        label_type = normalize_label_type(label_type)
        return cls(
            operator_number, label_path, id=record_id if record_id is not None else uuid4(),
            article=article, label_name=label_name.strip(), label_type=label_type,
            unit_printer=str(unit_printer or "").strip(),
            total_printer=str(total_printer or "").strip(),
            ip_address=str(ip_address or "").strip(), workstation_id=workstation_id,
        )


@dataclass(frozen=True)
class Workstation:
    """Рабочее место оператора: номер, принтеры и IP-адрес весов."""

    operator_number: str
    unit_printer: str = ""
    total_printer: str = ""
    ip_address: str = ""
    id: int | None = None

    @classmethod
    def from_fields(
        cls, operator_number: str, unit_printer: str = "", total_printer: str = "",
        ip_address: str = "", *, workstation_id: int | None = None
    ) -> "Workstation":
        number = normalize_operator_number(str(operator_number or ""))
        ip = str(ip_address or "").strip()
        if ip:
            try:
                ipaddress.ip_address(ip)
            except ValueError:
                raise ValueError("Укажите корректный IP-адрес весов.") from None
        return cls(
            operator_number=number,
            unit_printer=str(unit_printer or "").strip(),
            total_printer=str(total_printer or "").strip(),
            ip_address=ip,
            id=workstation_id,
        )
