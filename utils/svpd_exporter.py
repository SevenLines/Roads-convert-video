"""Формирование Access-файла SVPD."""

import shutil
from pathlib import Path

import pyodbc
from sqlalchemy import text

from utils.svpd_config import ACCESS_DRIVER
from utils.svpd_metadata import SVPDMetadata
from utils.svpd_schema import normalize


class SVPDExporter:
    """Создаёт файл SVPD и переносит данные дороги."""

    def __init__(self, service, sources, template_path, batch_rows, actual_filter, cancelled_type):
        self.service = service
        self.sources = sources
        self.template_path = template_path
        self.batch_rows = batch_rows
        self.actual_filter = actual_filter
        self.cancelled_type = cancelled_type

    def export(self, road_id, dest_path, actual_only=True):
        """Выгружает таблицы в транзакцию Access."""
        from utils.svpd_service import ExportResult

        service = self.service
        service.reset()
        destination = Path(dest_path)
        result = ExportResult(path=destination, road_id=road_id)
        if not self.template_path.is_file():
            raise RuntimeError(
                f"Не найден шаблон базы Access: {self.template_path}\n"
                "Без него нельзя создать файл СВПД."
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination.unlink()
        shutil.copyfile(self.template_path, destination)
        total = len(self.sources) + 1
        service.progress.emit(0, total, f"Создан файл {destination.name}")
        with service.engine.connect() as source:
            metadata = SVPDMetadata.read(source)
            result.road_name = SVPDMetadata.road_name(source, road_id)
            if result.road_name:
                service.progress.emit(0, total, f"Дорога: {result.road_name}")
            connection = pyodbc.connect(
                f"DRIVER={{{ACCESS_DRIVER}}};DBQ={destination.resolve()};", autocommit=False,
            )
            try:
                cursor = connection.cursor()
                existing = {row.table_name for row in cursor.tables(tableType="TABLE")}
                for step, spec in enumerate(self.sources, start=1):
                    service._check_cancel()
                    report = self._copy_table(
                        source, connection, cursor, existing, spec, metadata,
                        road_id, actual_only, result,
                    )
                    result.tables.append(report)
                    service.progress.emit(step, total, service._describe(report))
                connection.commit()
            except self.cancelled_type:
                result.cancelled = True
                try:
                    connection.rollback()
                except Exception:
                    pass
            finally:
                connection.close()
        result.size = destination.stat().st_size if destination.exists() else 0
        service.progress.emit(total, total, "Готово")
        return result

    def _copy_table(self, source, connection, cursor, existing, spec, metadata,
                    road_id, actual_only, result):
        """Копирует одну таблицу; ошибка одной таблицы не останавливает выгрузку."""
        from utils.svpd_service import TableReport

        report = TableReport(name=spec.name)
        try:
            if spec.name not in metadata:
                result.warnings.append(f"{spec.name}: таблицы нет в БД, пропущено")
                return report
            columns = SVPDMetadata.columns_for(spec, metadata)
            if not columns:
                result.warnings.append(f"{spec.name}: не найдено колонок, пропущено")
                return report
            SVPDMetadata.ensure_access_table(cursor, existing, spec.name, columns, report)
            sql = spec.sql + (self.actual_filter if spec.actual_filter and actual_only else "")
            names = ", ".join(f"[{column['name']}]" for column in columns)
            placeholders = ", ".join("?" for _ in columns)
            insert_sql = f"INSERT INTO [{spec.name}] ({names}) VALUES ({placeholders})"
            rows = source.execute(text(sql), {"road": road_id})
            while True:
                self.service._check_cancel()
                batch = rows.fetchmany(self.batch_rows)
                if not batch:
                    break
                cursor.executemany(
                    insert_sql,
                    [tuple(normalize(value) for value in row) for row in batch],
                )
                report.rows += len(batch)
            return report
        except self.cancelled_type:
            raise
        except Exception as exc:  # не валим всю выгрузку из-за одной таблицы
            report.error = str(exc).strip().splitlines()[0][:300]
            try:
                connection.rollback()
            except Exception:
                pass
            return report
