"""Прямой импорт SVPD-файла в SQL Server."""

import pyodbc

from utils.svpd_config import IMPORT_COLUMNS, IMPORT_MAX_KEYS, IMPORT_ORDER
from utils.svpd_file import ACCESS_DRIVER
from utils.svpd_schema import IMPORT_CONVERTERS


class SVPDImporter:
    """Переносит Access-таблицы в SQL Server одной транзакцией."""

    def __init__(
            self,
            service,
            order=IMPORT_ORDER,
            mappings=IMPORT_COLUMNS,
            max_keys=IMPORT_MAX_KEYS,
            batch_rows=200,
            steps=3,
    ):
        self.service = service
        self.order = order
        self.mappings = mappings
        self.max_keys = max_keys
        self.batch_rows = batch_rows
        self.steps = steps

    def import_file(self, path, new_name):
        """Открывает файл и завершает импорт либо выполняет откат."""
        service = self.service
        warnings = []
        source = pyodbc.connect(
            f"DRIVER={{{ACCESS_DRIVER}}};DBQ={path};", autocommit=True,
        )
        raw = None
        try:
            raw = service.engine.raw_connection()
            cursor = raw.cursor()
            db_columns = self._db_columns(cursor)
            offsets = self._max_ids(cursor, db_columns)
            file_columns = self._file_columns(source, self.order)
            before = offsets.get("Road", 0)
            for table in self.order:
                service._check_cancel()
                if table not in db_columns:
                    warnings.append(f"{table}: таблицы нет в базе — пропущено")
                    continue
                if not file_columns.get(table):
                    warnings.append(f"{table}: таблицы нет в файле — пропущено")
                    continue
                mappings = [item for item in self.mappings[table] if item[0] in db_columns[table]]
                if not mappings:
                    warnings.append(f"{table}: подходящих колонок нет — пропущено")
                    continue
                count = self._copy_table(source, cursor, table, offsets, mappings, file_columns[table])
                service.progress.emit(2, self.steps, f"{table}: {count} строк")
            cursor.execute("SELECT ID_Road FROM [dbo].[Road] WHERE ID_Road > ? ORDER BY ID_Road", before)
            road_ids = [int(row[0]) for row in cursor.fetchall()]
            if new_name:
                for road_id in road_ids:
                    cursor.execute("UPDATE [dbo].[Road] SET [Name] = ? WHERE ID_Road = ?", new_name, road_id)
            raw.commit()
            return road_ids, warnings
        except Exception:
            if raw is not None:
                try:
                    raw.rollback()
                except Exception:
                    pass
            raise
        finally:
            try:
                source.close()
            except Exception:
                pass
            if raw is not None:
                raw.close()

    @staticmethod
    def _db_columns(cursor):
        rows = cursor.execute(
            "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = 'dbo'"
        ).fetchall()
        result = {}
        for table, column in rows:
            result.setdefault(table, set()).add(column)
        return result

    def _max_ids(self, cursor, db_columns):
        offsets = {}
        for key, (table, column) in self.max_keys.items():
            if table not in db_columns:
                offsets[key] = 0
                continue
            cursor.execute(f"SELECT ISNULL(MAX([{column}]), 0) FROM [dbo].[{table}]")
            offsets[key] = int(cursor.fetchval() or 0)
        return offsets

    @staticmethod
    def _file_columns(source, tables):
        columns = {}
        cursor = source.cursor()
        try:
            for table in tables:
                names = {}
                try:
                    for row in cursor.columns(table=table):
                        if (row.table_name or "").lower() == table.lower():
                            names[row.column_name.lower()] = row.column_name
                except Exception:
                    pass
                columns[table] = names
        finally:
            cursor.close()
        return columns

    def _copy_table(self, source, cursor, table, offsets, mappings, file_columns):
        """Переносит строки одной таблицы пакетами."""
        used = []
        for db_column, file_column, key, default in mappings:
            if file_column is not None and file_column.lower() not in file_columns:
                file_column = None
            used.append((db_column, file_column, key, default, IMPORT_CONVERTERS.get(db_column)))
        selected, positions = [], []
        for index, item in enumerate(used):
            if item[1]:
                selected.append("[" + file_columns[item[1].lower()] + "]")
                positions.append(index)
        if not selected:
            return 0
        source_cursor = source.cursor()
        try:
            source_cursor.execute(f"SELECT {', '.join(selected)} FROM [{table}]")
            columns = ", ".join("[" + item[0] + "]" for item in used)
            placeholders = ", ".join("?" for _ in used)
            statement = f"INSERT INTO [dbo].[{table}] ({columns}) VALUES ({placeholders})"
            total = 0
            while True:
                self.service._check_cancel()
                batch = source_cursor.fetchmany(self.batch_rows)
                if not batch:
                    break
                rows = []
                for source_row in batch:
                    values = [None] * len(used)
                    for position, value in zip(positions, source_row):
                        values[position] = value
                    row = []
                    for index, item in enumerate(used):
                        _db_column, file_column, key, default, converter = item
                        value = default if file_column is None else values[index]
                        if file_column is not None and value is not None and key:
                            value += offsets.get(key, 0)
                        if converter is not None:
                            value = converter(value)
                        row.append(value)
                    rows.append(tuple(row))
                cursor.executemany(statement, rows)
                total += len(rows)
            return total
        finally:
            source_cursor.close()
