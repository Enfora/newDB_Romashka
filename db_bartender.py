"""Публикация полей этикеток в таблицах BarTender."""

from db_schema import _column_exists, _has_label_fields_table, _table_exists
from label_records import LabelFields


_BARTENDER_METADATA = ("label_id", "workstation_id", "operator_number", "article", "label_name", "label_path")
_BARTENDER_RESERVED = set(_BARTENDER_METADATA) | {"tableoid", "xmin", "cmin", "xmax", "cmax", "ctid", "oid"}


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
