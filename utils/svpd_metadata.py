"""Чтение метаданных SQL Server и определение структуры Access-таблиц."""

from sqlalchemy import text

from utils.svpd_schema import access_type


class SVPDMetadata:
    """Получает и преобразует метаданные таблиц SVPD."""

    @staticmethod
    def road_name(conn, road_id) -> str:
        """Возвращает название дороги, если таблица доступна."""
        try:
            row = conn.execute(
                text("SELECT [Name] FROM dbo.Road WHERE ID_Road = :road"),
                {"road": road_id},
            ).first()
            return (row[0] or "").strip() if row else ""
        except Exception:
            return ""

    @staticmethod
    def read(conn) -> dict[str, list[dict]]:
        """Возвращает колонки всех таблиц dbo в порядке их следования."""
        rows = conn.execute(
            text(
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE,"
                " CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE"
                " FROM INFORMATION_SCHEMA.COLUMNS"
                " WHERE TABLE_SCHEMA = 'dbo'"
                " ORDER BY TABLE_NAME, ORDINAL_POSITION"
            )
        ).fetchall()
        meta: dict[str, list[dict]] = {}
        for table, column, dtype, clen, prec, scale in rows:
            meta.setdefault(table, []).append(
                {
                    "name": column,
                    "type": dtype,
                    "len": clen,
                    "precision": prec,
                    "scale": scale,
                }
            )
        return meta

    @staticmethod
    def columns_for(spec, meta: dict) -> list[dict]:
        """Выбирает колонки таблицы, включённые в описание источника."""
        actual = meta.get(spec.name, [])
        if spec.columns is None:
            return list(actual)
        known = {column["name"] for column in actual}
        return [column for column in actual if column["name"] in spec.columns and known]

    @staticmethod
    def ensure_access_table(cur, existing, name, columns, report):
        """Создаёт таблицу в Access, если её ещё нет в шаблоне."""
        if name in existing:
            return
        ddl_cols = ",\n  ".join(
            f"[{column['name']}] {access_type(column['type'], column['len'], column['precision'], column['scale'])}"
            for column in columns
        )
        cur.execute(f"CREATE TABLE [{name}] (\n  {ddl_cols}\n)")
        existing.add(name)
        report.created = True
