import ipaddress
import json
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Thread
from uuid import UUID

from label_records import (LabelFields, LabelRecord, Workstation, normalize_operator_number,
                           validate_label_fields, with_system_fields)


CONFIG_PATH = Path(__file__).with_name("db_config.json")
LABEL_DATABASE = "DataForLabel"
_BARTENDER_METADATA = ("label_id", "workstation_id", "operator_number", "article", "label_name", "label_path")
_BARTENDER_RESERVED = set(_BARTENDER_METADATA) | {"tableoid", "xmin", "cmin", "xmax", "cmax", "ctid", "oid"}


def load_config(path: Path | None = None) -> dict:
    config_path = CONFIG_PATH if path is None else path
    with config_path.open(encoding="utf-8-sig") as file:
        config = json.load(file)
    if not isinstance(config, dict):
        raise ValueError(f"В файле {config_path.name} ожидается JSON-объект")

    config.setdefault("connect_timeout", 5)
    config.setdefault("ip_address", "")
    config.setdefault("stability_threshold", "5")
    config.setdefault("poll_interval", "0.01")
    config.setdefault("zero_threshold", "0.02")
    config.setdefault("unit_printer", "")
    config.setdefault("total_printer", "")
    return config


def _normalize_config(config: dict) -> dict:
    settings = dict(config)
    try:
        settings["port"] = int(settings.get("port", 5432))
    except (TypeError, ValueError):
        raise ValueError("Порт должен быть целым числом от 1 до 65535") from None
    if not 1 <= settings["port"] <= 65535:
        raise ValueError("Порт должен быть целым числом от 1 до 65535")

    try:
        settings["connect_timeout"] = int(settings.get("connect_timeout", 5))
    except (TypeError, ValueError):
        raise ValueError("Тайм-аут должен быть целым числом не меньше 2 секунд") from None
    if settings["connect_timeout"] < 2:
        raise ValueError("Тайм-аут должен быть целым числом не меньше 2 секунд")

    settings["ip_address"] = str(settings.get("ip_address", "")).strip()
    if settings["ip_address"]:
        try:
            ipaddress.ip_address(settings["ip_address"])
        except ValueError:
            raise ValueError("Укажите корректный IP-адрес весов") from None

    stability_threshold = str(settings.get("stability_threshold", "5")).strip()
    try:
        stability_value = int(stability_threshold)
    except (TypeError, ValueError):
        raise ValueError("Количество стабильных взвешиваний должно быть целым числом больше 0") from None
    if stability_value <= 0:
        raise ValueError("Количество стабильных взвешиваний должно быть целым числом больше 0")
    settings["stability_threshold"] = str(stability_value)

    poll_interval = str(settings.get("poll_interval", "0.01")).strip()
    try:
        poll_value = float(poll_interval)
    except (TypeError, ValueError):
        raise ValueError("Интервал опроса весов должен быть числом больше 0 секунд") from None
    if poll_value <= 0:
        raise ValueError("Интервал опроса весов должен быть числом больше 0 секунд")
    settings["poll_interval"] = poll_interval

    zero_threshold = str(settings.get("zero_threshold", "0.02")).strip()
    try:
        zero_value = float(zero_threshold)
    except (TypeError, ValueError):
        raise ValueError("Порог нуля должен быть числом не меньше 0") from None
    if zero_value < 0:
        raise ValueError("Порог нуля должен быть числом не меньше 0")
    settings["zero_threshold"] = zero_threshold

    settings["unit_printer"] = str(settings.get("unit_printer", "")).strip()
    settings["total_printer"] = str(settings.get("total_printer", "")).strip()

    return settings


def _write_config(settings: dict) -> None:
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG_PATH.parent, delete=False) as file:
            temp_path = Path(file.name)
            json.dump(settings, file, ensure_ascii=False, indent=2)
            file.write("\n")
        temp_path.replace(CONFIG_PATH)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def save_config(config: dict) -> dict:
    settings = _normalize_config(config)
    _write_config(settings)
    return settings


def save_ui_preferences(**preferences: str) -> None:
    try:
        settings = load_config()
    except FileNotFoundError:
        settings = {}
    settings.update(preferences)
    _write_config(settings)


def _connection_settings(config: dict) -> dict:
    settings = _normalize_config(config)
    for key in ("theme", "qt_style", "ip_address", "stability_threshold", "poll_interval", "zero_threshold",
                "unit_printer", "total_printer"):
        settings.pop(key, None)
    return settings


def check_connection(config: dict | None = None) -> None:
    import psycopg

    settings = _connection_settings(load_config() if config is None else config)
    with psycopg.connect(**settings):
        pass


def _admin_settings(config: dict) -> dict:
    settings = _connection_settings(config)
    settings.update(dbname="postgres", autocommit=True)
    return settings


def create_label_database(config: dict) -> bool:
    """Создаёт базу BarTender; возвращает False, если она уже существует."""
    import psycopg
    from psycopg import errors, sql

    with psycopg.connect(**_admin_settings(config)) as connection:
        existing = connection.execute(
            "SELECT 1 FROM pg_catalog.pg_database WHERE datname = %s", (LABEL_DATABASE,)
        ).fetchone()
        if existing is not None:
            return False
        try:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(LABEL_DATABASE)))
        except errors.DuplicateDatabase:
            return False
    return True


def drop_label_database(config: dict) -> bool:
    """Удаляет базу BarTender; возвращает False, если базы нет."""
    import psycopg
    from psycopg import errors, sql

    with psycopg.connect(**_admin_settings(config)) as connection:
        try:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(LABEL_DATABASE)))
        except errors.InvalidCatalogName:
            return False
    return True


def _label_settings(config: dict) -> dict:
    settings = _connection_settings(config)
    settings.update(dbname=LABEL_DATABASE, autocommit=False)
    return settings


def _table_exists(connection, table: str) -> bool:
    return bool(connection.execute(
        "SELECT to_regclass(%s) IS NOT NULL", (f"public.{table}",)
    ).fetchone()[0])


def _column_exists(connection, table: str, column: str) -> bool:
    return bool(connection.execute("""
        SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute
            WHERE attrelid = to_regclass(%s)
              AND attname = %s AND NOT attisdropped
        )
    """, (f"public.{table}", column)).fetchone()[0])


def _schema_ready(connection) -> bool:
    return (
        _table_exists(connection, "workstations")
        and _table_exists(connection, "label_records")
        and _column_exists(connection, "label_records", "workstation_id")
        and not _column_exists(connection, "label_records", "operator_id")
        and not _column_exists(connection, "label_records", "operator_location")
        and not _column_exists(connection, "label_records", "unit_printer")
        and not _column_exists(connection, "label_records", "total_printer")
        and not _table_exists(connection, "operators")
    )


def _ensure_label_schema(connection) -> None:
    if _schema_ready(connection):
        return
    connection.execute("SELECT pg_advisory_xact_lock(1480602961, 1)")
    if _schema_ready(connection):
        return

    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.workstations (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            operator_number text NOT NULL UNIQUE,
            unit_printer text NOT NULL DEFAULT '',
            total_printer text NOT NULL DEFAULT '',
            ip_address text NOT NULL DEFAULT ''
        )
    """)

    if not _table_exists(connection, "label_records"):
        connection.execute("""
            CREATE TABLE public.label_records (
                id uuid PRIMARY KEY,
                workstation_id bigint NOT NULL REFERENCES public.workstations (id),
                article varchar(10) NOT NULL DEFAULT '',
                label_name text NOT NULL DEFAULT '',
                label_type text NOT NULL DEFAULT 'Штучная',
                label_path text NOT NULL
            )
        """)
    else:
        has_operators = _table_exists(connection, "operators")
        has_operator_id = _column_exists(connection, "label_records", "operator_id")
        has_legacy = _column_exists(connection, "label_records", "operator_location")
        has_article = _column_exists(connection, "label_records", "article")
        has_name = _column_exists(connection, "label_records", "label_name")
        has_type = _column_exists(connection, "label_records", "label_type")
        has_unit_printer = _column_exists(connection, "label_records", "unit_printer")
        has_total_printer = _column_exists(connection, "label_records", "total_printer")

        if has_operators:
            connection.execute("""
                INSERT INTO public.workstations (operator_number)
                SELECT operator_number FROM public.operators
                ON CONFLICT (operator_number) DO NOTHING
            """)
        if has_legacy:
            connection.execute("""
                INSERT INTO public.workstations (operator_number)
                SELECT DISTINCT operator_location FROM public.label_records
                WHERE operator_location IS NOT NULL AND btrim(operator_location) <> ''
                ON CONFLICT (operator_number) DO NOTHING
            """)

        # Переносим принтеры со старых колонок label_records в рабочие места.
        if has_operators and has_operator_id and (has_unit_printer or has_total_printer):
            assignments = []
            selections = []
            for column in ("unit_printer", "total_printer"):
                if _column_exists(connection, "label_records", column):
                    assignments.append(
                        f"{column} = COALESCE(NULLIF(workstations.{column}, ''), x.{column}, '')"
                    )
                    selections.append(
                        f"MAX(NULLIF(btrim(COALESCE(labels.{column}, '')), '')) AS {column}"
                    )
            if selections:
                connection.execute(f"""
                    UPDATE public.workstations
                    SET {', '.join(assignments)}
                    FROM (
                        SELECT operators.operator_number, {', '.join(selections)}
                        FROM public.label_records AS labels
                        JOIN public.operators AS operators ON operators.id = labels.operator_id
                        GROUP BY operators.operator_number
                    ) AS x
                    WHERE workstations.operator_number = x.operator_number
                """)

        if not has_article:
            connection.execute("ALTER TABLE public.label_records ADD COLUMN article varchar(10) NOT NULL DEFAULT ''")
        if not has_name:
            connection.execute("ALTER TABLE public.label_records ADD COLUMN label_name text NOT NULL DEFAULT ''")
        if not has_type:
            connection.execute("ALTER TABLE public.label_records ADD COLUMN label_type text NOT NULL DEFAULT 'Штучная'")
        if not _column_exists(connection, "label_records", "workstation_id"):
            connection.execute(
                "ALTER TABLE public.label_records ADD COLUMN workstation_id bigint REFERENCES public.workstations (id)"
            )

        if has_operators and has_operator_id:
            connection.execute("""
                UPDATE public.label_records AS labels
                SET workstation_id = workstations.id
                FROM public.operators AS operators
                JOIN public.workstations AS workstations
                  ON workstations.operator_number = operators.operator_number
                WHERE labels.operator_id = operators.id AND labels.workstation_id IS NULL
            """)
        if has_legacy:
            connection.execute("""
                UPDATE public.label_records AS labels
                SET workstation_id = workstations.id
                FROM public.workstations AS workstations
                WHERE labels.operator_location = workstations.operator_number
                  AND labels.workstation_id IS NULL
            """)

        missing = connection.execute(
            "SELECT count(*) FROM public.label_records WHERE workstation_id IS NULL"
        ).fetchone()[0]
        if missing:
            raise ValueError(
                f"В таблице этикеток найдено записей без рабочего места: {missing}. "
                "Не удалось сопоставить старых операторов с рабочими местами."
            )
        connection.execute("ALTER TABLE public.label_records ALTER COLUMN workstation_id SET NOT NULL")
        for column in ("operator_id", "operator_location", "unit_printer", "total_printer"):
            if _column_exists(connection, "label_records", column):
                connection.execute(f"ALTER TABLE public.label_records DROP COLUMN {column}")

    if _table_exists(connection, "bartender_data"):
        if not _column_exists(connection, "bartender_data", "workstation_id"):
            connection.execute(
                "ALTER TABLE public.bartender_data ADD COLUMN workstation_id bigint REFERENCES public.workstations (id)"
            )
        connection.execute("""
            UPDATE public.bartender_data AS data
            SET workstation_id = labels.workstation_id
            FROM public.label_records AS labels
            WHERE labels.id = data.label_id AND data.workstation_id IS NULL
        """)
        if _column_exists(connection, "bartender_data", "operator_id"):
            connection.execute("ALTER TABLE public.bartender_data DROP COLUMN operator_id")

    if _table_exists(connection, "operators"):
        connection.execute("DROP TABLE public.operators CASCADE")


def load_workstations(config: dict) -> list[Workstation]:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        rows = connection.execute("""
            SELECT id, operator_number, unit_printer, total_printer, ip_address
            FROM public.workstations
            ORDER BY operator_number
        """).fetchall()
    return [
        Workstation(operator_number=number, unit_printer=unit_printer, total_printer=total_printer,
                    ip_address=ip_address, id=workstation_id)
        for workstation_id, number, unit_printer, total_printer, ip_address in rows
    ]


def save_workstation_record(config: dict, workstation: Workstation) -> Workstation:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        duplicate = connection.execute("""
            SELECT id FROM public.workstations
            WHERE operator_number = %s AND id <> COALESCE(%s, -1)
        """, (workstation.operator_number, workstation.id)).fetchone()
        if duplicate is not None:
            raise ValueError(f"Рабочее место с номером {workstation.operator_number!r} уже существует.")
        if workstation.id is None:
            row = connection.execute("""
                INSERT INTO public.workstations (operator_number, unit_printer, total_printer, ip_address)
                VALUES (%s, %s, %s, %s)
                RETURNING id
            """, (workstation.operator_number, workstation.unit_printer,
                  workstation.total_printer, workstation.ip_address)).fetchone()
            saved_id = row[0]
        else:
            row = connection.execute("""
                UPDATE public.workstations
                SET operator_number = %s, unit_printer = %s, total_printer = %s, ip_address = %s
                WHERE id = %s
                RETURNING id
            """, (workstation.operator_number, workstation.unit_printer,
                  workstation.total_printer, workstation.ip_address, workstation.id)).fetchone()
            if row is None:
                raise ValueError("Редактируемое рабочее место не найдено в базе данных.")
            saved_id = row[0]
    return Workstation(workstation.operator_number, workstation.unit_printer,
                       workstation.total_printer, workstation.ip_address, id=saved_id)


def delete_workstation_record(config: dict, workstation_id: int) -> bool:
    import psycopg
    from psycopg import errors

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        try:
            deleted = connection.execute(
                "DELETE FROM public.workstations WHERE id = %s RETURNING id", (workstation_id,)
            ).fetchone()
        except errors.ForeignKeyViolation as error:
            raise ValueError("Нельзя удалить рабочее место: к нему привязаны этикетки.") from error
    return deleted is not None


def load_operator_numbers(config: dict) -> list[str]:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        rows = connection.execute(
            "SELECT operator_number FROM public.workstations ORDER BY operator_number"
        ).fetchall()
    return [number for (number,) in rows]


def add_operator_number(config: dict, number: str) -> bool:
    import psycopg

    number = normalize_operator_number(number)
    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        result = connection.execute("""
            INSERT INTO public.workstations (operator_number) VALUES (%s)
            ON CONFLICT (operator_number) DO NOTHING RETURNING id
        """, (number,)).fetchone()
    return result is not None


def _has_label_fields_table(connection) -> bool:
    return connection.execute("SELECT to_regclass('public.label_fields') IS NOT NULL").fetchone()[0]


def _ensure_label_fields_table(connection) -> None:
    if not _has_label_fields_table(connection):
        connection.execute("SELECT pg_advisory_xact_lock(1480602961, 1)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS public.label_fields (
                label_id uuid PRIMARY KEY REFERENCES public.label_records (id) ON DELETE CASCADE,
                label_path text NOT NULL,
                fields jsonb NOT NULL
            )
        """)


def _store_label_fields(connection, record: LabelRecord, fields: LabelFields) -> None:
    from psycopg.types.json import Jsonb

    connection.execute("""
        INSERT INTO public.label_fields (label_id, label_path, fields)
        VALUES (%s, %s, %s)
        ON CONFLICT (label_id) DO UPDATE SET
            label_path = EXCLUDED.label_path,
            fields = EXCLUDED.fields
    """, (record.id, record.label_path, Jsonb(fields)))


def _ensure_bartender_data(connection) -> None:
    if not _table_exists(connection, "bartender_data"):
        connection.execute("SELECT pg_advisory_xact_lock(1480602961, 1)")
        if not _table_exists(connection, "bartender_data"):
            connection.execute("""
                CREATE TABLE public.bartender_data (
                    label_id uuid PRIMARY KEY REFERENCES public.label_records (id) ON DELETE CASCADE,
                    workstation_id bigint NOT NULL REFERENCES public.workstations (id),
                    operator_number text NOT NULL,
                    article varchar(10) NOT NULL,
                    label_name text NOT NULL,
                    label_path text NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS public.bartender_field_columns (
                    field_name text PRIMARY KEY,
                    column_name text NOT NULL UNIQUE
                )
            """)
            if _has_label_fields_table(connection):
                rows = connection.execute("""
                    SELECT labels.id, labels.workstation_id, workstations.operator_number,
                           labels.article, labels.label_name, labels.label_path, snapshots.fields
                    FROM public.label_records AS labels
                    JOIN public.workstations AS workstations ON workstations.id = labels.workstation_id
                    JOIN public.label_fields AS snapshots
                      ON snapshots.label_id = labels.id AND snapshots.label_path = labels.label_path
                """).fetchall()
                for *metadata, fields in rows:
                    _publish_bartender_fields(connection, tuple(metadata), fields)
            return
    if not _table_exists(connection, "bartender_field_columns"):
        connection.execute("""
            CREATE TABLE IF NOT EXISTS public.bartender_field_columns (
                field_name text PRIMARY KEY,
                column_name text NOT NULL UNIQUE
            )
        """)
    if not _column_exists(connection, "bartender_data", "workstation_id"):
        connection.execute(
            "ALTER TABLE public.bartender_data ADD COLUMN workstation_id bigint REFERENCES public.workstations (id)"
        )
        connection.execute("""
            UPDATE public.bartender_data AS data
            SET workstation_id = labels.workstation_id
            FROM public.label_records AS labels
            WHERE labels.id = data.label_id AND data.workstation_id IS NULL
        """)


def _publish_bartender_fields(connection, metadata: tuple, fields: LabelFields) -> None:
    from psycopg import sql

    columns = dict(connection.execute("SELECT field_name, column_name FROM public.bartender_field_columns").fetchall())
    values = {str(name): "" if value is None else str(value) for name, value in fields}
    used_names = _BARTENDER_RESERVED | {name.casefold() for name in columns.values()}
    for name in values:
        if name in columns:
            continue
        column = name
        if not column or len(column.encode("utf-8")) > 63 or column.casefold() in used_names:
            number = len(columns) + 1
            while f"bt_field_{number}" in used_names:
                number += 1
            column = f"bt_field_{number}"
        connection.execute(sql.SQL("ALTER TABLE public.bartender_data ADD COLUMN {} text").format(sql.Identifier(column)))
        connection.execute(
            "INSERT INTO public.bartender_field_columns (field_name, column_name) VALUES (%s, %s)", (name, column)
        )
        columns[name] = column
        used_names.add(column.casefold())

    names = (*_BARTENDER_METADATA, *columns.values())
    updates = [sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(name)) for name in names[1:]]
    connection.execute(
        sql.SQL("""
            INSERT INTO public.bartender_data ({columns}) VALUES ({params})
            ON CONFLICT (label_id) DO UPDATE SET {updates}
        """).format(
            columns=sql.SQL(", ").join(map(sql.Identifier, names)),
            params=sql.SQL(", ").join(sql.Placeholder() for _ in names),
            updates=sql.SQL(", ").join(updates),
        ),
        (*metadata, *(values.get(name) for name in columns)),
    )


def _ensure_field_descriptions_table(connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.label_field_descriptions (
            label_path text NOT NULL,
            field_name text NOT NULL,
            description text NOT NULL DEFAULT '',
            PRIMARY KEY (label_path, field_name)
        )
    """)


def save_field_descriptions(config: dict, label_path: str, descriptions: dict[str, str]) -> None:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_field_descriptions_table(connection)
        connection.execute("DELETE FROM public.label_field_descriptions WHERE label_path = %s", (label_path,))
        rows = [(label_path, str(name), "" if value is None else str(value))
                for name, value in descriptions.items()]
        for row in rows:
            connection.execute(
                "INSERT INTO public.label_field_descriptions (label_path, field_name, description) "
                "VALUES (%s, %s, %s) ON CONFLICT (label_path, field_name) DO UPDATE SET description = EXCLUDED.description",
                row,
            )


def load_field_descriptions(config: dict, label_path: str) -> dict[str, str]:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_field_descriptions_table(connection)
        rows = connection.execute(
            "SELECT field_name, description FROM public.label_field_descriptions WHERE label_path = %s",
            (label_path,),
        ).fetchall()
    return {str(name): str(description or "") for name, description in rows}


class LabelFieldList(list):
    """Список полей с прикреплёнными описаниями из базы."""

    def __init__(self, fields=(), descriptions: dict[str, str] | None = None) -> None:
        super().__init__(fields)
        self.descriptions = dict(descriptions or {})


def load_label_fields(config: dict, record: LabelRecord) -> LabelFields:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        if not _has_label_fields_table(connection):
            return LabelFieldList(with_system_fields([]))
        row = connection.execute("""
            SELECT fields FROM public.label_fields
            WHERE label_id = %s AND label_path = %s
        """, (record.id, record.label_path)).fetchone()
        _ensure_field_descriptions_table(connection)
        description_rows = connection.execute(
            "SELECT field_name, description FROM public.label_field_descriptions WHERE label_path = %s",
            (record.label_path,),
        ).fetchall()
    fields = [(str(name), "" if value is None else str(value)) for name, value in row[0]] if row is not None else []
    descriptions = {str(name): str(description or "") for name, description in description_rows}
    return LabelFieldList(with_system_fields(fields), descriptions)


def save_label_record(config: dict, record: LabelRecord, *, fields: LabelFields | None = None) -> None:
    import psycopg

    if fields is not None:
        fields = validate_label_fields(fields)
    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_schema(connection)
        # Согласуем обновление снимка и столбцов источника между клиентами.
        connection.execute("SELECT pg_advisory_xact_lock(1480602961, 1)")
        _ensure_bartender_data(connection)
        if fields is not None:
            _ensure_label_fields_table(connection)
        workstation = connection.execute("""
            SELECT id, operator_number FROM public.workstations WHERE operator_number = %s
        """, (record.operator_number,)).fetchone()
        if workstation is None:
            raise ValueError(
                f"Рабочее место оператора {record.operator_number!r} не найдено. "
                "Добавьте его в форме рабочих мест."
            )
        persisted = connection.execute("""
            INSERT INTO public.label_records (id, workstation_id, article, label_name, label_type, label_path)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                workstation_id = EXCLUDED.workstation_id,
                article = EXCLUDED.article,
                label_name = EXCLUDED.label_name,
                label_type = EXCLUDED.label_type,
                label_path = EXCLUDED.label_path
            RETURNING id, article, label_name, label_type
        """, (record.id, workstation[0], record.article, record.label_name,
              record.label_type, record.label_path)).fetchone()
        if persisted != (record.id, record.article, record.label_name, record.label_type):
            raise ValueError("PostgreSQL не подтвердил сохранение артикула, наименования и типа этикетки.")
        if fields is not None:
            _store_label_fields(connection, record, fields)
        elif _has_label_fields_table(connection):
            snapshot = connection.execute(
                "SELECT fields FROM public.label_fields WHERE label_id = %s AND label_path = %s",
                (record.id, record.label_path),
            ).fetchone()
            if snapshot is not None:
                fields = snapshot[0]
        if fields is None:
            connection.execute("DELETE FROM public.bartender_data WHERE label_id = %s", (record.id,))
        else:
            metadata = (record.id, workstation[0], workstation[1], record.article,
                        record.label_name, record.label_path)
            _publish_bartender_fields(connection, metadata, fields)


def delete_label_record(config: dict, record_id: UUID) -> bool:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        # Связанные поля удаляются в той же транзакции по внешнему ключу ON DELETE CASCADE.
        deleted = connection.execute(
            "DELETE FROM public.label_records WHERE id = %s RETURNING id", (record_id,)
        ).fetchone()
    return deleted is not None


LABEL_CREATION_HISTORY_TABLE = "label_creation_history"


def _ensure_label_creation_history_table(connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.label_creation_history (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            label_id uuid,
            label_path text NOT NULL DEFAULT '',
            label_type text NOT NULL,
            article text NOT NULL DEFAULT '',
            label_name text NOT NULL DEFAULT '',
            weight double precision NOT NULL DEFAULT 0,
            source text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL
        )
    """)


def save_label_creation(config: dict, *, label_id: UUID | None, label_path: str, label_type: str,
                        article: str, label_name: str, weight: float, source: str,
                        created_at=None) -> None:
    import psycopg
    from datetime import datetime

    if created_at is None:
        created_at = datetime.now().astimezone()
    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_creation_history_table(connection)
        connection.execute("""
            INSERT INTO public.label_creation_history
                (label_id, label_path, label_type, article, label_name, weight, source, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (label_id, label_path, label_type, article, label_name, weight, source, created_at))


def load_label_creation_history(config: dict, limit: int = 200) -> list[tuple]:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        _ensure_label_creation_history_table(connection)
        rows = connection.execute("""
            SELECT created_at, label_type, source, weight, article, label_name, label_path
            FROM public.label_creation_history
            ORDER BY id DESC
            LIMIT %s
        """, (limit,)).fetchall()
    return list(rows)


def load_label_records(config: dict, *, on_connected: Callable[[], None] | None = None) -> list[LabelRecord]:
    import psycopg

    with psycopg.connect(**_label_settings(config)) as connection:
        if on_connected is not None:
            on_connected()
        _ensure_label_schema(connection)
        _ensure_bartender_data(connection)
        rows = connection.execute("""
            SELECT labels.id, workstations.operator_number, labels.article, labels.label_name,
                   labels.label_type, labels.label_path, workstations.unit_printer,
                   workstations.total_printer, workstations.ip_address, workstations.id
            FROM public.label_records AS labels
            JOIN public.workstations AS workstations ON workstations.id = labels.workstation_id
            ORDER BY workstations.operator_number, labels.article, labels.label_path, labels.id
        """).fetchall()
    return [
        LabelRecord(number, path, id=record_id, article=article, label_name=name, label_type=label_type,
                    unit_printer=unit_printer, total_printer=total_printer, ip_address=ip_address,
                    workstation_id=workstation_id)
        for (record_id, number, article, name, label_type, path, unit_printer, total_printer,
             ip_address, workstation_id) in rows
    ]


class DatabaseOperations:
    def __init__(self, write: Callable[[str], object]) -> None:
        self._write = write
        self._worker: Thread | None = None

    @property
    def busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def test_connection(self, settings: dict) -> None:
        self._start(check_connection, settings, "Проверяю подключение…")

    def create_database(self, settings: dict) -> None:
        self._start(self._create, settings, f"Проверяю наличие базы данных {LABEL_DATABASE}…")

    def delete_database(self, settings: dict) -> None:
        self._start(self._delete, settings, f"Удаляю базу данных {LABEL_DATABASE}…")

    def save_label(
        self, settings: dict, record: LabelRecord, receive: Callable[[LabelRecord], None], *, fields: LabelFields | None = None
    ) -> None:
        def save(config: dict) -> str:
            save_label_record(config, record, fields=fields)
            receive(record)
            result = f"ОК: запись {record.id} сохранена в базе данных {LABEL_DATABASE}."
            if fields is not None:
                result += f" Сохранено полей: {len(fields)}."
            return result

        self._start(save, settings, f"Сохраняю запись в базе данных {LABEL_DATABASE}…")

    def copy_label(
        self, settings: dict, source: LabelRecord, record: LabelRecord, receive: Callable[[LabelRecord], None],
        *, fields: LabelFields | None = None
    ) -> None:
        def copy(config: dict) -> str:
            copied_fields = fields if fields is not None else load_label_fields(config, source)
            save_label_record(config, record, fields=copied_fields)
            receive(record)
            return (f"ОК: запись {source.id} скопирована в новую запись {record.id}. "
                    f"Сохранено полей: {len(copied_fields)}.")

        self._start(copy, settings, f"Копирую запись в базе данных {LABEL_DATABASE}…")

    def delete_label(self, settings: dict, record_id: UUID, receive: Callable[[], None]) -> None:
        def delete(config: dict) -> str:
            deleted = delete_label_record(config, record_id)
            receive()
            if deleted:
                return "ОК: этикетка и её поля удалены из базы данных."
            return "Этикетка уже отсутствует в базе данных."

        self._start(delete, settings, "Удаляю выбранную этикетку…")

    def load_labels(self, settings: dict, receive: Callable[[list[LabelRecord]], None]) -> None:
        def connected() -> None:
            self._write(f"ОК: подключение к {LABEL_DATABASE}. Загружаю список этикеток…\n")

        def load(config: dict) -> str:
            records = load_label_records(config, on_connected=connected)
            receive(records)
            return f"ОК: загружено записей: {len(records)}."

        self._start(load, settings, f"Проверяю доступ к базе данных {LABEL_DATABASE}…")

    def load_operators(self, settings: dict, receive: Callable[[list[str]], None]) -> None:
        def load(config: dict) -> str:
            numbers = load_operator_numbers(config)
            receive(numbers)
            return f"ОК: загружено номеров операторов: {len(numbers)}."

        self._start(load, settings, "Загружаю номера операторов…")

    def add_operator(self, settings: dict, number: str, receive: Callable[[str], None]) -> None:
        def add(config: dict) -> str:
            created = add_operator_number(config, number)
            receive(number)
            if created:
                return f"ОК: номер оператора {number!r} добавлен."
            return f"Номер оператора {number!r} уже существует."

        self._start(add, settings, "Добавляю номер оператора…")

    def load_workstations(self, settings: dict, receive: Callable[[list[Workstation]], None]) -> None:
        def load(config: dict) -> str:
            workstations = load_workstations(config)
            receive(workstations)
            return f"ОК: загружено рабочих мест: {len(workstations)}."

        self._start(load, settings, "Загружаю рабочие места операторов…")

    def save_workstation(self, settings: dict, workstation: Workstation,
                         receive: Callable[[Workstation], None]) -> None:
        def save(config: dict) -> str:
            saved = save_workstation_record(config, workstation)
            receive(saved)
            return f"ОК: рабочее место {saved.operator_number!r} сохранено."

        self._start(save, settings, f"Сохраняю рабочее место {workstation.operator_number!r}…")

    def delete_workstation(self, settings: dict, workstation_id: int,
                           receive: Callable[[int], None]) -> None:
        def delete(config: dict) -> str:
            deleted = delete_workstation_record(config, workstation_id)
            receive(workstation_id)
            return "ОК: рабочее место удалено." if deleted else "Рабочее место уже отсутствует в базе данных."

        self._start(delete, settings, "Удаляю рабочее место…")

    @staticmethod
    def _create(settings: dict) -> str:
        if create_label_database(settings):
            return f"ОК: база данных {LABEL_DATABASE} создана."
        return f"База данных {LABEL_DATABASE} уже существует."

    @staticmethod
    def _delete(settings: dict) -> str:
        if drop_label_database(settings):
            return f"ОК: база данных {LABEL_DATABASE} удалена."
        return f"База данных {LABEL_DATABASE} не найдена."

    def _start(self, operation: Callable[[dict], str | None], settings: dict, message: str) -> None:
        if self.busy:
            return
        self._write(f"{message}\n")
        self._worker = Thread(target=self._run, args=(operation, dict(settings)), daemon=True)
        self._worker.start()

    def _run(self, operation: Callable[[dict], str | None], settings: dict) -> None:
        try:
            result = operation(settings)
        except Exception as error:
            self._write(f"Ошибка: {error}\n")
        else:
            self._write(f"{result or 'ОК'}\n")
