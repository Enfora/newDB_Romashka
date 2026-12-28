"""Подготовка схемы PostgreSQL и перенос данных старых версий."""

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


def _ensure_field_descriptions_table(connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS public.label_field_descriptions (
            label_path text NOT NULL,
            field_name text NOT NULL,
            description text NOT NULL DEFAULT '',
            PRIMARY KEY (label_path, field_name)
        )
    """)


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
