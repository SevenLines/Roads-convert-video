"""Координация операций импорта и экспорта SVPD."""

import time
from pathlib import Path

from utils.svpd_config import (
    ACTUAL_FILTER,
    BATCH_ROWS,
    IMPORT_MAX_PATH,
    IMPORT_STEPS,
    TEMPLATE_PATH,
)
from utils.svpd_exporter import SVPDExporter
from utils.svpd_file import IMPORT_REQUIRED_TABLES, inspect_svpd_file
from utils.svpd_importer import SVPDImporter
from utils.svpd_service import ALL_SOURCES, ImportResult, _Cancelled, _first_line


class SVPDImportOperations:
    """Проверяет файл и выбирает серверный или прямой импорт."""

    def __init__(self, service):
        self.service = service

    def import_file(self, path, road_name=None, rename=True):
        """Импортирует файл, сохраняя контракт результата и прогресса."""
        service = self.service
        service.reset()
        source = Path(path)
        new_name = (road_name or source.stem).strip() if rename else ""
        result = ImportResult(path=source, road_name=new_name)
        started = time.perf_counter()
        if not source.is_file():
            result.error = f"файл не найден: {source}"
            return result
        service.progress.emit(1, IMPORT_STEPS, "Проверка файла...")
        try:
            counts, warnings = inspect_svpd_file(source)
        except Exception as exc:
            result.error = "не удалось открыть файл: " + _first_line(exc)
            return result
        result.file_rows = counts
        result.warnings.extend(warnings)
        missing = [table for table in IMPORT_REQUIRED_TABLES if table not in counts]
        if missing:
            result.error = "в файле нет таблиц: " + ", ".join(missing)
            return result

        service.progress.emit(2, IMPORT_STEPS, "Загрузка дороги в базу...")
        direct = len(str(source.resolve())) > IMPORT_MAX_PATH
        if direct:
            result.warnings.append(
                f"путь длиннее {IMPORT_MAX_PATH} символов — @pathDataFile "
                "(varchar(100)) его не примет, грузим файл напрямую"
            )
        if not direct:
            try:
                result.road_ids = service._run_server_import(source, new_name)
            except Exception as exc:
                if not service._provider_unavailable(exc):
                    result.error = _first_line(exc)
                    result.seconds = time.perf_counter() - started
                    return result
                direct = True
                result.warnings.append(
                    "процедура [dbo].[ExportImport] недоступна на этом сервере "
                    "(OLE DB Jet 4.0): " + _first_line(exc)
                    + " — грузим файл напрямую (Access ODBC -> SQL Server)"
                )
        if direct:
            try:
                road_ids, direct_warnings = self.run_client_import(source, new_name)
            except Exception as exc:
                result.error = _first_line(exc)
                result.seconds = time.perf_counter() - started
                return result
            result.road_ids = road_ids
            result.warnings.extend(direct_warnings)
            result.direct = True
        result.seconds = time.perf_counter() - started
        service.progress.emit(IMPORT_STEPS, IMPORT_STEPS, "Готово")
        return result

    def run_client_import(self, path, new_name):
        """Создаёт импортёр и передаёт ему операцию прямой загрузки."""
        importer = SVPDImporter(self.service, steps=IMPORT_STEPS)
        return importer.import_file(path, new_name)


class SVPDExportOperations:
    """Фасад для совместимости с прежним API экспорта."""

    def __init__(self, service):
        self.service = service

    def export_road(self, road_id, dest_path, actual_only=True):
        exporter = SVPDExporter(
            self.service,
            ALL_SOURCES,
            TEMPLATE_PATH,
            BATCH_ROWS,
            ACTUAL_FILTER,
            _Cancelled,
        )
        return exporter.export(road_id, dest_path, actual_only)
