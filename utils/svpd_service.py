"""Публичный фасад SVPD и совместимые импорты."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from utils.svpd_config import (
    ACTUAL_FILTER,
    BATCH_ROWS,
    IMPORT_COLUMNS,
    IMPORT_MAX_KEYS,
    IMPORT_MAX_PATH,
    IMPORT_ORDER,
    IMPORT_STEPS,
    PROVIDER_ERROR_MARKERS,
    TEMPLATE_PATH,
)
from utils.svpd_file import IMPORT_IGNORED_TABLES, IMPORT_REQUIRED_TABLES, inspect_svpd_file
from utils.svpd_metadata import SVPDMetadata
from utils.svpd_schema import (
    IMPORT_CONVERTERS,
    access_type,
    normalize as _normalize,
    svpd_bytes as _svpd_bytes,
    svpd_guid as _svpd_guid,
)

# Константы и типы доступны здесь для старых потребителей модуля.
# noqa: F401 — намеренные реэкспорты для совместимости импортов.

ATTRIBUTE_COLUMNS = (
    "ID_Attribute", "ID_High", "ID_Operator", "L1", "L2", "Moment",
    "Class_Attribute", "ID_Type_Attr", "ID_Format", "Status", "Description",
    "Image_Points", "Image_Counts",
)
PARAMS_COLUMNS = ("ID_Param", "ID_Attribute", "ID_List", "ValueParam", "Suffix")


@dataclass(frozen=True)
class SourceSpec:
    """Одна выгружаемая таблица и соответствующий SQL-запрос."""

    name: str
    sql: str
    columns: tuple[str, ...] | None = None
    actual_filter: bool = False


ROAD_SOURCES = (
    SourceSpec("Road", "SELECT dbo.Road.* FROM dbo.Road WHERE dbo.Road.ID_Road = :road"),
    SourceSpec("Way",
               "SELECT dbo.Way.* FROM dbo.Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road"),
    SourceSpec("High",
               "SELECT dbo.High.* FROM dbo.High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road"),
    SourceSpec("SurveySection",
               "SELECT dbo.SurveySection.* FROM dbo.SurveySection INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road"),
    SourceSpec("Survey_Item",
               "SELECT dbo.Survey_Item.* FROM dbo.Survey_Item WHERE dbo.Survey_Item.ID_Survey_Item IN (SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road)"),
    SourceSpec("Attribute",
               "SELECT dbo.Attribute.ID_Attribute, dbo.Attribute.ID_High, dbo.Attribute.ID_Operator, dbo.Attribute.L1, dbo.Attribute.L2, dbo.Attribute.Moment, dbo.Attribute.Class_Attribute, dbo.Attribute.ID_Type_Attr, dbo.Attribute.ID_Format, dbo.Attribute.Status, dbo.Attribute.Description, dbo.Attribute.Image_Points, dbo.Attribute.Image_Counts FROM dbo.High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road INNER JOIN dbo.Attribute ON dbo.High.ID_High = dbo.Attribute.ID_High WHERE dbo.Road.ID_Road = :road",
               ATTRIBUTE_COLUMNS, True),
    SourceSpec("Params",
               "SELECT dbo.Params.ID_Param, dbo.Params.ID_Attribute, dbo.Params.ID_List, dbo.Params.ValueParam, dbo.Params.Suffix FROM dbo.High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road INNER JOIN dbo.Attribute ON dbo.High.ID_High = dbo.Attribute.ID_High INNER JOIN dbo.Params ON dbo.Attribute.ID_Attribute = dbo.Params.ID_Attribute WHERE dbo.Road.ID_Road = :road",
               PARAMS_COLUMNS, True),
    SourceSpec("Unit",
               "SELECT dbo.Unit.* FROM dbo.Unit WHERE dbo.Unit.ID_Survey_Item IN (SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road)"),
    SourceSpec("UnitParams",
               "SELECT dbo.UnitParams.* FROM dbo.UnitParams WHERE dbo.UnitParams.ID_Unit IN (SELECT dbo.Unit.ID_Unit FROM dbo.Unit WHERE dbo.Unit.ID_Survey_Item IN (SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road))"),
    SourceSpec("Triangulation",
               "SELECT dbo.Triangulation.* FROM dbo.Triangulation INNER JOIN dbo.High ON dbo.Triangulation.ID_High = dbo.High.ID_High INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road"),
    SourceSpec("Junction",
               "SELECT dbo.Junction.* FROM dbo.Junction WHERE dbo.Junction.ID_Junction IN (SELECT dbo.RelationWJ.ID_Junction FROM dbo.RelationWJ INNER JOIN dbo.Way ON dbo.RelationWJ.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road)"),
    SourceSpec("RelationWJ",
               "SELECT dbo.RelationWJ.* FROM dbo.RelationWJ INNER JOIN dbo.Way ON dbo.RelationWJ.ID_Way = dbo.Way.ID_Way INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road WHERE dbo.Road.ID_Road = :road"),
)


def _ref(name):
    return SourceSpec(name, f"SELECT * FROM dbo.[{name}]")


REF_SOURCES = tuple(
    _ref(name)
    for name in (
        "Reper", "AreaRoad", "ViewReper", "Photo_Description", "Area",
        "Change_Types", "DBInfo", "Font_map", "Group_Description", "Groups",
        "Icon_Image", "Icons", "Job", "Lists", "Lists_of_Lists", "Object",
        "ObjectsDescriptions", "TB_Item", "Toolbar", "Type_Reper",
        "Types_Description", "UnitParamList", "UnitType", "SectionOfTime",
    )
)
ALL_SOURCES = ROAD_SOURCES + REF_SOURCES


def default_file_name(road_id, road_name=""):
    """Формирует безопасное имя SVPD-файла."""
    base = f"{road_id} {road_name or ''}".strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")[:120]
    return (base or f"road_{road_id}") + ".svpd"


@dataclass
class TableReport:
    """Итог обработки одной таблицы."""

    name: str
    rows: int = 0
    created: bool = False
    error: str | None = None


@dataclass
class ExportResult:
    """Итог выгрузки дороги."""

    path: Path
    road_id: int
    road_name: str = ""
    tables: list[TableReport] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    size: int = 0
    cancelled: bool = False

    @property
    def total_rows(self):
        return sum(table.rows for table in self.tables)

    @property
    def errors(self):
        return [f"{table.name}: {table.error}" for table in self.tables if table.error]

    @property
    def ok(self):
        return not self.cancelled and not self.errors


@dataclass
class ImportResult:
    """Итог загрузки одного файла SVPD."""

    path: Path
    road_name: str = ""
    road_ids: list[int] = field(default_factory=list)
    #: сколько строк было в файле: {таблица: строк}
    file_rows: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    seconds: float = 0.0
    cancelled: bool = False
    error: str | None = None
    #: файл загружен напрямую (Access ODBC -> SQL Server), а не процедурой
    direct: bool = False

    @property
    def road_id(self):
        return self.road_ids[0] if self.road_ids else None

    @property
    def file_total(self):
        return sum(value for value in self.file_rows.values() if value > 0)

    @property
    def ok(self):
        return not self.cancelled and self.error is None


class _Cancelled(Exception):
    """Внутренний сигнал отмены."""


def _first_line(exc):
    """Возвращает первую строку ошибки."""
    message = str(exc).strip() or exc.__class__.__name__
    return message.splitlines()[0][:400]


class SVPDService(QObject):
    """Публичный фасад операций экспорта и импорта SVPD."""

    progress = Signal(int, int, str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._cancel = False

    def cancel(self):
        """Просит остановить работу между пакетами."""
        self._cancel = True

    def reset(self):
        self._cancel = False

    def _check_cancel(self):
        if self._cancel:
            raise _Cancelled

    def road_name(self, road_id):
        """Возвращает название дороги или пустую строку."""
        try:
            from sqlalchemy import text
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT [Name] FROM dbo.Road WHERE ID_Road = :road"),
                    {"road": road_id},
                ).first()
            return (row[0] or "").strip() if row else ""
        except Exception:
            return ""

    def export_road(self, road_id, dest_path, actual_only=True):
        """Выгружает дорогу в файл."""
        from utils.svpd_operations import SVPDExportOperations
        return SVPDExportOperations(self).export_road(road_id, dest_path, actual_only)

    def import_file(self, path, road_name=None, rename=True):
        """Загружает файл в базу."""
        from utils.svpd_operations import SVPDImportOperations
        return SVPDImportOperations(self).import_file(path, road_name, rename)

    def _run_server_import(self, path, new_name):
        """Запускает серверную процедуру и переименование транзакционно."""
        raw = self.engine.raw_connection()
        try:
            cursor = raw.cursor()
            before = int(cursor.execute("SELECT ISNULL(MAX(ID_Road), 0) FROM dbo.Road").fetchval() or 0)
            # тот же вызов, что и в ручном скрипте:
            # exec ExportImport '<файл>', '', 0, 1
            cursor.execute(
                "EXEC [dbo].[ExportImport] @pathDataFile = ?, @condition_Selection = '', @bexport = 0, @nTimeIdx = 1",
                str(path))
            while cursor.nextset():
                pass
            cursor.execute("SELECT ID_Road FROM dbo.Road WHERE ID_Road > ? ORDER BY ID_Road", before)
            road_ids = [int(row[0]) for row in cursor.fetchall()]
            if new_name:
                for road_id in road_ids:
                    cursor.execute("UPDATE [dbo].[Road] SET [Name] = ? WHERE ID_Road = ?", new_name, road_id)
            raw.commit()
            return road_ids
        except Exception:
            try:
                raw.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                # процедура включает XACT_ABORT — соединение уйдёт в пул чистым
                raw.cursor().execute("SET XACT_ABORT OFF")
            except Exception:
                pass
            raw.close()

    @staticmethod
    def _provider_unavailable(exc):
        """Проверяет признаки недоступного OLE DB Jet на сервере."""
        return any(marker in str(exc).lower() for marker in PROVIDER_ERROR_MARKERS)

    @staticmethod
    def _db_columns(cursor):
        """Совместимый прокси структуры колонок базы."""
        from utils.svpd_importer import SVPDImporter
        importer = SVPDImporter(None, (), {}, {}, BATCH_ROWS, IMPORT_STEPS)
        return importer._db_columns(cursor)

    @staticmethod
    def _max_ids(cursor, db_columns):
        from utils.svpd_importer import SVPDImporter
        importer = SVPDImporter(None, (), {}, IMPORT_MAX_KEYS, BATCH_ROWS, IMPORT_STEPS)
        return importer._max_ids(cursor, db_columns)

    @staticmethod
    def _file_columns(source, tables):
        from utils.svpd_importer import SVPDImporter
        importer = SVPDImporter(None, (), {}, {}, BATCH_ROWS, IMPORT_STEPS)
        return importer._file_columns(source, tables)

    @staticmethod
    def _read_metadata(conn):
        """Совместимый прокси чтения метаданных базы."""
        return SVPDMetadata.read(conn)

    @staticmethod
    def _road_name(conn, road_id):
        """Совместимый прокси получения названия дороги."""
        return SVPDMetadata.road_name(conn, road_id)

    @staticmethod
    def _columns_for(spec, meta):
        return SVPDMetadata.columns_for(spec, meta)

    @staticmethod
    def _ensure_table(cur, existing, name, columns, report):
        return SVPDMetadata.ensure_access_table(cur, existing, name, columns, report)

    @staticmethod
    def _describe(report):
        if report.error:
            return f"{report.name}: ошибка — {report.error}"
        mark = " (создана)" if report.created else ""
        return f"{report.name}: {report.rows} строк{mark}"


class SVPDWorker(QThread):
    """Поток выгрузки дороги."""

    progress = Signal(int, int, str)
    done = Signal(object)  # ExportResult

    def __init__(self, engine, road_id, dest_path, actual_only=True):
        super().__init__()
        self.service = SVPDService(engine)
        self.service.progress.connect(self.progress)
        self.road_id, self.dest_path, self.actual_only = road_id, dest_path, actual_only

    def cancel(self):
        self.service.cancel()

    def run(self):
        try:
            result = self.service.export_road(self.road_id, self.dest_path, self.actual_only)
        except Exception as exc:
            result = ExportResult(path=Path(self.dest_path), road_id=self.road_id)
            result.warnings.append(str(exc).strip().splitlines()[0][:400])
        self.done.emit(result)


class SVPDImportWorker(QThread):
    """Поток загрузки одного файла SVPD."""

    progress = Signal(int, int, str)
    done = Signal(object)  # ImportResult

    def __init__(self, engine, path, rename=True):
        super().__init__()
        self.service = SVPDService(engine)
        self.service.progress.connect(self.progress)
        self.path, self.rename = Path(path), rename

    def run(self):
        try:
            result = self.service.import_file(self.path, rename=self.rename)
        except Exception as exc:
            result = ImportResult(path=self.path)
            result.error = _first_line(exc)
        self.done.emit(result)
