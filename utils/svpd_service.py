"""Выгрузка одной дороги в отдельный файл СВПД (мини-копия БД в формате Access).

СВПД (SVPDAdmin) по команде «выгрузить дорогу в файл» создаёт в рабочей БД
представления ``V_Road``, ``V_Way``, ``V_High`` … с фильтром
``Road.ID_Road = <id>``, читает их через ADO и складывает строки в MDB-файл,
после чего представления удаляет. Справочники (иконки, группы, типы атрибутов
и т.п.) при этом копируются целиком, без фильтра по дороге.

Этот модуль повторяет ту же операцию на стороне клиента: не создаёт объектов в
БД и не требует включённых «Ad Hoc Distributed Queries».

* Структура файла берётся из шаблона ``resources/svpd_template.mdb`` (пустая
  база Jet 4). Недостающие таблицы создаются по метаданным SQL Server.
* Данные читаются pyodbc из SQL Server и вставляются пачками в Access.
* Дорожные таблицы фильтруются по ``ID_Road``, справочники копируются полностью.

Отличие от ``[dbo].[ExportImport]`` (@bexport=1): та процедура умеет только
вставлять в уже существующие таблицы, ограничена списком из 8 таблиц и требует
``OPENDATASOURCE`` с 32-битным провайдером ``Microsoft.Jet.OLEDB.4.0`` на
сервере БД.

Обратная операция — загрузка файла СВПД в базу — выполняется той же процедурой
``[dbo].[ExportImport]`` с ``@bexport = 0`` (``import_file``): она читает MDB
через ``OPENDATASOURCE`` на сервере, добавляет строки с новыми ID и создаёт
новую дорогу, после чего ей присваивается имя файла (как в ручном скрипте).
"""

from __future__ import annotations

import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import pyodbc
from PySide6.QtCore import QObject, QThread, Signal
from sqlalchemy import text

#: Пустая база Jet 4, из которой копируется целевой файл. Access ODBC не умеет
#: создавать файл базы, поэтому шаблон обязателен.
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "resources" / "svpd_template.mdb"

ACCESS_DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"

#: Сколько строк вставлять одним пакетом.
BATCH_ROWS = 200

# ---------- Параметры загрузки в базу ----------

#: @pathDataFile в процедуре объявлен как varchar(100) — длиннее не пролезет.
IMPORT_MAX_PATH = 100

#: Таблицы, без которых ``[dbo].[ExportImport]`` дорогу не загрузит.
IMPORT_REQUIRED_TABLES = (
    "Road", "Way", "High", "Attribute", "Params", "Survey_Item",
)

#: Таблицы файла, которые процедура не переносит в базу (импорт их игнорирует).
IMPORT_IGNORED_TABLES = ("Junction", "RelationWJ")

#: Шагов прогресса у загрузки одного файла (проверка → загрузка → итог).
IMPORT_STEPS = 3

#: Как переносить таблицы файла в базу, если процедура недоступна.
#: (колонка базы, колонка файла (None — константа), ключ смещения ID,
#: значение по умолчанию для пустой колонки).
IMPORT_COLUMNS = {
    "Road": (
        ("ID_Road", "ID_Road", "Road", 0),
        ("Name", "Name", "", ""),
        ("ShName", "ShName", "", None),
        ("Code1", "Code1", "", None),
        ("Code2", "Code2", "", None),
        ("Type", "Type", "", None),
    ),
    "Way": (
        ("ID_Way", "ID_Way", "Way", 0),
        ("ID_Road", "ID_Road", "Road", 0),
        ("Description", "Description", "", None),
        ("Direction", "Direction", "", None),
    ),
    "High": (
        ("ID_High", "ID_High", "High", 0),
        ("ID_Way", "ID_Way", "Way", 0),
        ("Description", "Description", "", None),
        ("Start", "Start", "", None),
        ("Stop", "Stop", "", None),
        ("L0_X", "L0_X", "", None),
        ("L0_Y", "L0_Y", "", None),
        ("L0_Z", "L0_Z", "", None),
        ("Photo_Path", "Photo_Path", "", None),
    ),
    "Survey_Item": (
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("Moment", "Moment", "", None),
        ("Description", "Description", "", None),
        ("Direction", "Direction", "", 0),
        ("Folder", "Folder", "", ""),
        ("latitude", "latitude", "", 0.0),
        ("longitude", "longitude", "", 0.0),
        ("height", "height", "", None),
        ("Local_Camera_Data", "Local_Camera_Data", "", None),
        ("DataManager_version", "DataManager_version", "", None),
        ("GUID_trajectory", "GUID_trajectory", "", None),
        ("lane", "lane", "", None),
    ),
    "SurveySection": (
        ("ID_Section", "ID_Section", "Section", 0),
        ("ID_High", "ID_High", "High", 0),
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("L1_Survey", None, "", None),
        ("L2_Survey", None, "", None),
        ("Direction", "Direction", "", None),
        ("Lane", "lane", "", None),
    ),
    "Unit": (
        ("ID_Unit", "ID_Unit", "Unit", 0),
        ("ID_UnitParent", "ID_UnitParent", "", None),
        ("ID_UnitType", "ID_UnitType", "", 0),
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("ID_Number", "ID_Number", "", 0),
        ("Name", "Name", "", None),
        ("HardwareName", "HardwareName", "", None),
        ("FileName", "FileName", "", None),
        ("Data", "Data", "", None),
        ("X", "X", "", 0.0),
        ("Y", "Y", "", 0.0),
        ("Z", "Z", "", None),
        ("course", "course", "", None),
        ("careen", "careen", "", None),
        ("tangage", "tangage", "", None),
        ("TimeOffset", "TimeOffset", "", None),
    ),
    "UnitParams": (
        ("ID_Unit", "ID_Unit", "Unit", 0),
        ("ID_UnitParamList", "ID_UnitParamList", "", 0),
        ("ParamValue", "ParamValue", "", ""),
    ),
    "Attribute": (
        ("ID_Attribute", "ID_Attribute", "Attribute", 0),
        ("ID_High", "ID_High", "High", 0),
        ("ID_Operator", "ID_Operator", "", 0),
        ("L1", "L1", "", 0),
        ("L2", "L2", "", 0),
        ("Moment", "Moment", "", None),
        ("Class_Attribute", "Class_Attribute", "", None),
        ("ID_Type_Attr", "ID_Type_Attr", "", None),
        ("ID_Format", "ID_Format", "", None),
        ("Status", "Status", "", None),
        ("Description", "Description", "", None),
        ("Image_Points", "Image_Points", "", None),
        ("Image_Counts", "Image_Counts", "", None),
        ("ID_RegDate", None, "", 1),
        ("ID_DelDate", None, "", None),
    ),
    "Params": (
        ("ID_Param", "ID_Param", "", 0),
        ("ID_Attribute", "ID_Attribute", "Attribute", 0),
        ("ID_List", "ID_List", "", None),
        ("ValueParam", "ValueParam", "", None),
        ("Suffix", "Suffix", "", None),
        ("ID_RegDate", None, "", 1),
    ),
    "Triangulation": (
        ("Lmin", "Lmin", "", None),
        ("Lmax", "Lmax", "", None),
        ("ID_High", "ID_High", "High", 0),
        ("ID_Object", "ID_Object", "Object", 0),
        ("Data", "Data", "", None),
    ),
}

#: Порядок вставки: сначала родители (Road → Way → High → …).
IMPORT_ORDER = (
    "Road", "Way", "High", "Survey_Item", "SurveySection",
    "Unit", "UnitParams", "Attribute", "Params", "Triangulation",
)

#: Откуда брать смещение ID: ключ → (таблица базы, колонка).
IMPORT_MAX_KEYS = {
    "Road": ("Road", "ID_Road"),
    "Way": ("Way", "ID_Way"),
    "High": ("High", "ID_High"),
    "Attribute": ("Attribute", "ID_Attribute"),
    "Survey_Item": ("Survey_Item", "ID_Survey_Item"),
    "Section": ("SurveySection", "ID_Section"),
    "Unit": ("Unit", "ID_Unit"),
    "Object": ("Triangulation", "ID_Object"),
}


# ---------- Описание источников ----------

@dataclass(frozen=True)
class SourceSpec:
    """Одна выгружаемая таблица.

    ``sql`` — запрос к SQL Server; ``:road`` подставляется как параметр.
    ``columns`` — какие колонки копировать (``None`` — все имеющиеся).
    ``actual_filter`` — добавить фильтр актуальности атрибутов
    (``ID_RegDate`` / ``ID_DelDate`` через ``GetIDDateSection``), как в СВПД.
    """

    name: str
    sql: str
    columns: tuple[str, ...] | None = None
    actual_filter: bool = False


#: Фильтр актуальности из представления ``V_Attribute`` трассы СВПД.
ACTUAL_FILTER = (
    " AND (dbo.Attribute.ID_RegDate IN (SELECT ID_Date FROM dbo.GetIDDateSection(0, 1)))"
    " AND (dbo.Attribute.ID_DelDate IN (SELECT ID_Date FROM dbo.GetIDDateSection(1, 1))"
    " OR dbo.Attribute.ID_DelDate IS NULL)"
)

#: Колонки ``Attribute`` в том составе, в котором их копирует СВПД
#: (без служебных ``ID_RegDate`` / ``ID_DelDate``).
ATTRIBUTE_COLUMNS = (
    "ID_Attribute", "ID_High", "ID_Operator", "L1", "L2", "Moment",
    "Class_Attribute", "ID_Type_Attr", "ID_Format", "Status", "Description",
    "Image_Points", "Image_Counts",
)

#: Колонки ``Params`` в составе СВПД (без ``ID_RegDate``).
PARAMS_COLUMNS = ("ID_Param", "ID_Attribute", "ID_List", "ValueParam", "Suffix")

#: Таблицы, относящиеся к дороге: выборка ограничена ``Road.ID_Road``.
ROAD_SOURCES: tuple[SourceSpec, ...] = (
    SourceSpec(
        "Road",
        "SELECT dbo.Road.* FROM dbo.Road WHERE dbo.Road.ID_Road = :road",
    ),
    SourceSpec(
        "Way",
        "SELECT dbo.Way.* FROM dbo.Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " WHERE dbo.Road.ID_Road = :road",
    ),
    SourceSpec(
        "High",
        "SELECT dbo.High.* FROM dbo.High"
        " INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " WHERE dbo.Road.ID_Road = :road",
    ),
    SourceSpec(
        "SurveySection",
        "SELECT dbo.SurveySection.* FROM dbo.SurveySection"
        " INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High"
        " INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " WHERE dbo.Road.ID_Road = :road",
    ),
    SourceSpec(
        "Survey_Item",
        "SELECT dbo.Survey_Item.* FROM dbo.Survey_Item"
        " WHERE dbo.Survey_Item.ID_Survey_Item IN ("
        "  SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection"
        "  INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High"
        "  INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        "  INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        "  WHERE dbo.Road.ID_Road = :road)",
    ),
    SourceSpec(
        "Attribute",
        "SELECT dbo.Attribute.ID_Attribute, dbo.Attribute.ID_High,"
        " dbo.Attribute.ID_Operator, dbo.Attribute.L1, dbo.Attribute.L2,"
        " dbo.Attribute.Moment, dbo.Attribute.Class_Attribute,"
        " dbo.Attribute.ID_Type_Attr, dbo.Attribute.ID_Format, dbo.Attribute.Status,"
        " dbo.Attribute.Description, dbo.Attribute.Image_Points,"
        " dbo.Attribute.Image_Counts"
        " FROM dbo.High"
        " INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " INNER JOIN dbo.Attribute ON dbo.High.ID_High = dbo.Attribute.ID_High"
        " WHERE dbo.Road.ID_Road = :road",
        columns=ATTRIBUTE_COLUMNS,
        actual_filter=True,
    ),
    SourceSpec(
        "Params",
        "SELECT dbo.Params.ID_Param, dbo.Params.ID_Attribute, dbo.Params.ID_List,"
        " dbo.Params.ValueParam, dbo.Params.Suffix"
        " FROM dbo.High"
        " INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " INNER JOIN dbo.Attribute ON dbo.High.ID_High = dbo.Attribute.ID_High"
        " INNER JOIN dbo.Params ON dbo.Attribute.ID_Attribute = dbo.Params.ID_Attribute"
        " WHERE dbo.Road.ID_Road = :road",
        columns=PARAMS_COLUMNS,
        actual_filter=True,
    ),
    SourceSpec(
        "Unit",
        "SELECT dbo.Unit.* FROM dbo.Unit"
        " WHERE dbo.Unit.ID_Survey_Item IN ("
        "  SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection"
        "  INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High"
        "  INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        "  INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        "  WHERE dbo.Road.ID_Road = :road)",
    ),
    SourceSpec(
        "UnitParams",
        "SELECT dbo.UnitParams.* FROM dbo.UnitParams"
        " WHERE dbo.UnitParams.ID_Unit IN ("
        "  SELECT dbo.Unit.ID_Unit FROM dbo.Unit"
        "  WHERE dbo.Unit.ID_Survey_Item IN ("
        "   SELECT dbo.SurveySection.ID_Survey_Item FROM dbo.SurveySection"
        "   INNER JOIN dbo.High ON dbo.SurveySection.ID_High = dbo.High.ID_High"
        "   INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        "   INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        "   WHERE dbo.Road.ID_Road = :road))",
    ),
    SourceSpec(
        "Triangulation",
        "SELECT dbo.Triangulation.* FROM dbo.Triangulation"
        " INNER JOIN dbo.High ON dbo.Triangulation.ID_High = dbo.High.ID_High"
        " INNER JOIN dbo.Way ON dbo.High.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " WHERE dbo.Road.ID_Road = :road",
    ),
    SourceSpec(
        "Junction",
        "SELECT dbo.Junction.* FROM dbo.Junction"
        " WHERE dbo.Junction.ID_Junction IN ("
        "  SELECT dbo.RelationWJ.ID_Junction FROM dbo.RelationWJ"
        "  INNER JOIN dbo.Way ON dbo.RelationWJ.ID_Way = dbo.Way.ID_Way"
        "  INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        "  WHERE dbo.Road.ID_Road = :road)",
    ),
    SourceSpec(
        "RelationWJ",
        "SELECT dbo.RelationWJ.* FROM dbo.RelationWJ"
        " INNER JOIN dbo.Way ON dbo.RelationWJ.ID_Way = dbo.Way.ID_Way"
        " INNER JOIN dbo.Road ON dbo.Way.ID_Road = dbo.Road.ID_Road"
        " WHERE dbo.Road.ID_Road = :road",
    ),
)


def _ref(name: str) -> SourceSpec:
    return SourceSpec(name, f"SELECT * FROM dbo.[{name}]")


#: Справочники: СВПД копирует их целиком, без фильтра по дороге.
REF_SOURCES: tuple[SourceSpec, ...] = tuple(
    _ref(name)
    for name in (
        "Reper",
        "AreaRoad",
        "ViewReper",
        "Photo_Description",
        "Area",
        "Change_Types",
        "DBInfo",
        "Font_map",
        "Group_Description",
        "Groups",
        "Icon_Image",
        "Icons",
        "Job",
        "Lists",
        "Lists_of_Lists",
        "Object",
        "ObjectsDescriptions",
        "TB_Item",
        "Toolbar",
        "Type_Reper",
        "Types_Description",
        "UnitParamList",
        "UnitType",
        "SectionOfTime",
    )
)

ALL_SOURCES: tuple[SourceSpec, ...] = ROAD_SOURCES + REF_SOURCES


# ---------- Типы SQL Server -> Access ----------

def access_type(data_type: str, char_len, precision, scale) -> str:
    """Отображает тип колонки SQL Server в тип Access (Jet 4)."""
    t = (data_type or "").lower()
    if t in ("int", "smallint", "tinyint"):
        return "INTEGER"
    if t == "bigint":
        return "BIGINT"
    if t == "bit":
        return "BIT"
    if t == "real":
        return "SINGLE"
    if t == "float":
        return "DOUBLE"
    if t in ("decimal", "numeric"):
        p = int(precision or 18)
        s = int(scale or 0)
        p = max(1, min(p, 28))  # Jet: максимум 28 значащих цифр
        s = max(0, min(s, p))
        return f"DECIMAL({p},{s})"
    if t in ("money", "smallmoney"):
        return "CURRENCY"
    if t in ("char", "varchar", "nchar", "nvarchar", "sysname"):
        n = char_len if char_len is not None else 255
        # -1 = MAX
        return f"VARCHAR({n})" if 0 < n <= 255 else "MEMO"
    if t in ("text", "ntext", "xml"):
        return "MEMO"
    if t in ("date", "datetime", "datetime2", "smalldatetime", "datetimeoffset", "time"):
        return "DATETIME"
    if t in ("binary", "varbinary", "image", "timestamp", "rowversion"):
        return "LONGBINARY"
    if t == "uniqueidentifier":
        return "VARCHAR(38)"
    return "MEMO"


def _normalize(value):
    """Приводит значения pyodbc к тому, что принимает драйвер Access."""
    if isinstance(value, uuid.UUID):
        return str(value).upper()
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, bytearray):
        return bytes(value)
    return value


def _svpd_bytes(value):
    """Бинарная колонка файла: Jet отдаёт bytes, но встречается и текст."""
    if value is None:
        return None
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace") if value else None
    return value


def _svpd_guid(value):
    """``uniqueidentifier``: пустая строка из файла не должна ломать вставку."""
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


#: Преобразования значений при прямой загрузке файла в базу. Ключ — колонка
#: базы: бинарные поля Access отдаёт как bytes, GUID — как строку с фигурными
#: скобками (SQL Server такое принимает, а пустую строку — нет).
IMPORT_CONVERTERS = {
    "Image_Points": _svpd_bytes,
    "Image_Counts": _svpd_bytes,
    "Local_Camera_Data": _svpd_bytes,
    "Data": _svpd_bytes,
    "GUID_trajectory": _svpd_guid,
}

#: Признаки того, что OLE DB Jet 4.0 на сервере не поднимается (ошибки
#: 7302/7303/7412 «не удалось проинициализировать объект источника данных
#: поставщика»). В этом случае файл грузится напрямую, минуя процедуру.
PROVIDER_ERROR_MARKERS = (
    "7302", "7303", "7412",
    "opendatasource", "ole db", "oledb", "microsoft.jet", "ace.oledb",
    "linked server", "связанного сервера", "поставщика ole db",
    "неопознанная ошиб",
)


def default_file_name(road_id, road_name: str = "") -> str:
    """Имя файла выгрузки по умолчанию: ``<id> <название>.mdb``."""
    base = f"{road_id} {road_name or ''}".strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    base = base.strip(" .")[:120]
    return (base or f"road_{road_id}") + ".svpd"


# ---------- Результат ----------

@dataclass
class TableReport:
    """Что получилось с одной таблицей."""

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
    def total_rows(self) -> int:
        return sum(t.rows for t in self.tables)

    @property
    def errors(self) -> list[str]:
        return [f"{t.name}: {t.error}" for t in self.tables if t.error]

    @property
    def ok(self) -> bool:
        return not self.cancelled and not self.errors


@dataclass
class ImportResult:
    """Итог загрузки одного файла СВПД в базу."""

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
    def road_id(self) -> int | None:
        return self.road_ids[0] if self.road_ids else None

    @property
    def file_total(self) -> int:
        return sum(n for n in self.file_rows.values() if n > 0)

    @property
    def ok(self) -> bool:
        return not self.cancelled and self.error is None


class _Cancelled(Exception):
    """Внутренний сигнал отмены."""


def _first_line(exc: BaseException) -> str:
    """Первая строка текста ошибки (для лога и подсказок)."""
    message = str(exc).strip() or exc.__class__.__name__
    return message.splitlines()[0][:400]


def inspect_svpd_file(path) -> tuple[dict[str, int], list[str]]:
    """Читает файл СВПД через Access ODBC: ``{таблица: строк}`` и предупреждения.

    Нужна до вызова процедуры: сразу видно, тот ли это файл и есть ли в нём
    таблицы, которые ``[dbo].[ExportImport]`` ожидает найти.
    """
    counts: dict[str, int] = {}
    warnings: list[str] = []

    conn = pyodbc.connect(f"DRIVER={{{ACCESS_DRIVER}}};DBQ={Path(path).resolve()};")
    try:
        cur = conn.cursor()
        names = [row.table_name for row in cur.tables(tableType="TABLE")]
        for name in names:
            try:
                cur.execute(f"SELECT COUNT(*) FROM [{name}]")
                counts[name] = int(cur.fetchval() or 0)
            except Exception:
                counts[name] = 0
    finally:
        conn.close()

    missing = [t for t in IMPORT_REQUIRED_TABLES if t not in counts]
    if missing:
        warnings.append("в файле нет таблиц: " + ", ".join(missing))
    if counts.get("Unit") == 0 and "Unit" not in missing:
        warnings.append(
            "таблица Unit в файле пуста — Survey_Item пойдёт по старой ветке "
            "импорта (ID_Survey/ID_Team/Video_Name), возможна ошибка"
        )
    ignored = [t for t in IMPORT_IGNORED_TABLES if t in counts]
    if ignored:
        warnings.append(
            "процедура не переносит " + ", ".join(ignored)
            + " — эти данные останутся только в файле"
        )
    extra = [t for t in counts if t not in IMPORT_REQUIRED_TABLES]
    if extra:
        warnings.append(
            f"справочники ({len(extra)} табл.) не загружаются: дорога встанет "
            "на справочники базы"
        )
    return counts, warnings


# ---------- Сервис ----------

class SVPDService(QObject):
    """Выгружает одну дорогу в отдельный файл СВПД (.mdb).

    Работа блокирующая: вызывать из отдельного потока (см. ``SVPDWorker``).
    """

    #: (шаг, всего шагов, сообщение для лога)
    progress = Signal(int, int, str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._cancel = False

    # ----- управление -----

    def cancel(self):
        """Просит прервать выгрузку (проверяется между пакетами)."""
        self._cancel = True

    def reset(self):
        self._cancel = False

    def _check_cancel(self):
        if self._cancel:
            raise _Cancelled

    # ----- основные шаги -----

    def road_name(self, road_id) -> str:
        """Название дороги (для заголовка диалога и имени файла)."""
        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT [Name] FROM dbo.Road WHERE ID_Road = :road"),
                    {"road": road_id},
                ).first()
            return (row[0] or "").strip() if row else ""
        except Exception:
            return ""

    def export_road(self, road_id, dest_path, actual_only: bool = True) -> ExportResult:
        """Выгружает дорогу ``road_id`` в файл ``dest_path``.

        ``actual_only`` — копировать только актуальные атрибуты
        (``ID_RegDate``/``ID_DelDate``), как это делает СВПД.
        """
        self.reset()
        dest = Path(dest_path)
        result = ExportResult(path=dest, road_id=road_id)

        if not TEMPLATE_PATH.is_file():
            raise RuntimeError(
                f"Не найден шаблон базы Access: {TEMPLATE_PATH}\n"
                "Без него нельзя создать файл СВПД."
            )

        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        shutil.copyfile(TEMPLATE_PATH, dest)

        sources = list(ALL_SOURCES)
        total = len(sources) + 1
        self.progress.emit(0, total, f"Создан файл {dest.name}")

        with self.engine.connect() as src:
            meta = self._read_metadata(src)
            result.road_name = self._road_name(src, road_id)
            if result.road_name:
                self.progress.emit(0, total, f"Дорога: {result.road_name}")

            conn = pyodbc.connect(
                f"DRIVER={{{ACCESS_DRIVER}}};DBQ={dest.resolve()};", autocommit=False
            )
            try:
                cur = conn.cursor()
                existing = {
                    r.table_name for r in cur.tables(tableType="TABLE")
                }

                for step, spec in enumerate(sources, start=1):
                    self._check_cancel()
                    report = self._copy_table(
                        src, conn, cur, existing, spec, meta, road_id,
                        actual_only, result,
                    )
                    result.tables.append(report)
                    self.progress.emit(
                        step, total, self._describe(report),
                    )
                conn.commit()
            except _Cancelled:
                result.cancelled = True
                try:
                    conn.rollback()
                except Exception:
                    pass
            finally:
                conn.close()

        result.size = dest.stat().st_size if dest.exists() else 0
        self.progress.emit(total, total, "Готово")
        return result

    # ----- загрузка файла СВПД в базу -----

    def import_file(
            self, path, road_name: str | None = None, rename: bool = True,
    ) -> ImportResult:
        """Загружает файл СВПД в базу.

        Сначала пробуем процедуру ``[dbo].[ExportImport]`` — тем же вызовом, что
        в ручном скрипте::

            exec ExportImport '<файл>', '', 0, 1;
            UPDATE Road SET Name = '<имя файла>' WHERE ID_Road = <новая дорога>;

        Если OLE DB Jet 4.0 на сервере не поднимается (ошибки 7302/7303/7412 —
        «не удалось проинициализировать объект источника данных поставщика»),
        файл грузится напрямую: Access ODBC читает MDB, pyodbc вставляет строки
        в SQL Server с теми же сдвигами ID и тем же составом колонок, что пишет
        процедура (в результате поднят флаг ``direct``).

        ``rename`` — назвать новую дорогу именем файла (как в скрипте),
        ``road_name`` — своё название вместо имени файла.
        """
        self.reset()
        src = Path(path)
        new_name = (road_name or src.stem).strip() if rename else ""
        result = ImportResult(path=src, road_name=new_name)
        started = time.perf_counter()

        if not src.is_file():
            result.error = f"файл не найден: {src}"
            return result
        path_text = str(src.resolve())

        self.progress.emit(1, IMPORT_STEPS, "Проверка файла...")
        try:
            counts, warnings = inspect_svpd_file(src)
        except Exception as exc:
            result.error = "не удалось открыть файл: " + _first_line(exc)
            return result
        result.file_rows = counts
        result.warnings.extend(warnings)

        missing = [t for t in IMPORT_REQUIRED_TABLES if t not in counts]
        if missing:
            result.error = "в файле нет таблиц: " + ", ".join(missing)
            return result

        self.progress.emit(2, IMPORT_STEPS, "Загрузка дороги в базу...")
        direct = len(path_text) > IMPORT_MAX_PATH
        if direct:
            result.warnings.append(
                f"путь длиннее {IMPORT_MAX_PATH} символов — @pathDataFile "
                "(varchar(100)) его не примет, грузим файл напрямую"
            )

        if not direct:
            try:
                result.road_ids = self._run_server_import(src, new_name)
            except Exception as exc:
                if not self._provider_unavailable(exc):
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
                road_ids, direct_warnings = self._run_client_import(src, new_name)
            except Exception as exc:
                result.error = _first_line(exc)
                result.seconds = time.perf_counter() - started
                return result
            result.road_ids = road_ids
            result.warnings.extend(direct_warnings)
            result.direct = True

        result.seconds = time.perf_counter() - started
        self.progress.emit(IMPORT_STEPS, IMPORT_STEPS, "Готово")
        return result

    def _run_server_import(self, path: Path, new_name: str) -> list[int]:
        """Вызов процедуры + переименование новой дороги; всё одной транзакцией."""
        raw = self.engine.raw_connection()
        try:
            cur = raw.cursor()
            before = int(
                cur.execute("SELECT ISNULL(MAX(ID_Road), 0) FROM dbo.Road").fetchval()
                or 0
            )
            # тот же вызов, что и в ручном скрипте:
            # exec ExportImport '<файл>', '', 0, 1
            cur.execute(
                "EXEC [dbo].[ExportImport] @pathDataFile = ?,"
                " @condition_Selection = '', @bexport = 0, @nTimeIdx = 1",
                str(path),
            )
            while cur.nextset():
                pass
            cur.execute(
                "SELECT ID_Road FROM dbo.Road WHERE ID_Road > ? ORDER BY ID_Road",
                before,
            )
            road_ids = [int(row[0]) for row in cur.fetchall()]
            if new_name:
                for road_id in road_ids:
                    cur.execute(
                        "UPDATE [dbo].[Road] SET [Name] = ? WHERE ID_Road = ?",
                        new_name,
                        road_id,
                    )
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

    # ----- прямая загрузка файла (процедура недоступна) -----

    @staticmethod
    def _provider_unavailable(exc: BaseException) -> bool:
        """Похоже ли на невозможность поднять OLE DB Jet 4.0 на сервере."""
        message = str(exc).lower()
        return any(marker in message for marker in PROVIDER_ERROR_MARKERS)

    def _run_client_import(
            self, path: Path, new_name: str,
    ) -> tuple[list[int], list[str]]:
        """Прямая загрузка файла: Access ODBC -> SQL Server, одной транзакцией.

        Повторяет ветку ``@bexport = 0`` процедуры ``[dbo].[ExportImport]``:
        строки файла переезжают с новыми ID (сдвиг на ``MAX(ID)`` таблицы),
        ``Attribute`` получает ``ID_RegDate = 1`` и ``ID_DelDate = NULL``,
        ``Params`` — ``ID_RegDate = 1`` и ``ID_Param`` без сдвига (PK нет),
        ``SurveySection.L1_Survey/L2_Survey`` — ``NULL``, ``High.ID_Junction``
        не переносится.

        Возвращает ``(ID новых дорог, предупреждения)``.
        """
        warnings: list[str] = []
        src = pyodbc.connect(
            f"DRIVER={{{ACCESS_DRIVER}}};DBQ={path};", autocommit=True,
        )
        raw = self.engine.raw_connection()
        try:
            cur = raw.cursor()
            db_columns = self._db_columns(cur)
            offsets = self._max_ids(cur, db_columns)
            file_columns = self._file_columns(src, IMPORT_ORDER)

            before = offsets.get("Road", 0)
            for table in IMPORT_ORDER:
                if table not in db_columns:
                    warnings.append(f"{table}: таблицы нет в базе — пропущено")
                    continue
                if not file_columns.get(table):
                    warnings.append(f"{table}: таблицы нет в файле — пропущено")
                    continue
                mappings = [
                    m for m in IMPORT_COLUMNS[table] if m[0] in db_columns[table]
                ]
                if not mappings:
                    warnings.append(f"{table}: подходящих колонок нет — пропущено")
                    continue
                rows = self._copy_from_file(
                    src, cur, table, offsets, mappings, file_columns[table],
                )
                self.progress.emit(2, IMPORT_STEPS, f"{table}: {rows} строк")

            cur.execute(
                "SELECT ID_Road FROM [dbo].[Road] WHERE ID_Road > ? ORDER BY ID_Road",
                before,
            )
            road_ids = [int(row[0]) for row in cur.fetchall()]
            if new_name:
                for road_id in road_ids:
                    cur.execute(
                        "UPDATE [dbo].[Road] SET [Name] = ? WHERE ID_Road = ?",
                        new_name,
                        road_id,
                    )
            raw.commit()
            return road_ids, warnings
        except Exception:
            try:
                raw.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                src.close()
            except Exception:
                pass
            raw.close()

    @staticmethod
    def _db_columns(cur) -> dict[str, set[str]]:
        """Колонки таблиц ``dbo`` базы: ``{таблица: {колонки}}``."""
        rows = cur.execute(
            "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS"
            " WHERE TABLE_SCHEMA = 'dbo'"
        ).fetchall()
        columns: dict[str, set[str]] = {}
        for table, column in rows:
            columns.setdefault(table, set()).add(column)
        return columns

    @staticmethod
    def _max_ids(cur, db_columns) -> dict[str, int]:
        """``MAX(ID)`` по таблицам, к ID которых прибавляются ID из файла."""
        offsets: dict[str, int] = {}
        for key, (table, column) in IMPORT_MAX_KEYS.items():
            if table not in db_columns:
                offsets[key] = 0
                continue
            cur.execute(
                f"SELECT ISNULL(MAX([{column}]), 0) FROM [dbo].[{table}]"
            )
            offsets[key] = int(cur.fetchval() or 0)
        return offsets

    @staticmethod
    def _file_columns(src, tables) -> dict[str, dict[str, str]]:
        """Колонки таблиц файла: ``{таблица: {нижний регистр: как в файле}}``."""
        columns: dict[str, dict[str, str]] = {}
        cur = src.cursor()
        try:
            for table in tables:
                names: dict[str, str] = {}
                try:
                    for row in cur.columns(table=table):
                        if (row.table_name or "").lower() == table.lower():
                            names[row.column_name.lower()] = row.column_name
                except Exception:
                    pass
                columns[table] = names
        finally:
            cur.close()
        return columns

    def _copy_from_file(
            self, src, cur, table: str, offsets: dict, mappings, file_cols: dict,
    ) -> int:
        """Копирует одну таблицу файла в базу пачками; возвращает число строк."""
        used = []
        for db_col, file_col, key, default in mappings:
            if file_col is not None and file_col.lower() not in file_cols:
                file_col = None  # такой колонки в файле нет — берём значение по умолчанию
            used.append(
                (db_col, file_col, key, default, IMPORT_CONVERTERS.get(db_col))
            )

        select_cols: list[str] = []
        positions: list[int] = []
        for index, item in enumerate(used):
            if item[1]:
                select_cols.append("[" + file_cols[item[1].lower()] + "]")
                positions.append(index)
        if not select_cols:
            return 0

        src_cur = src.cursor()
        src_cur.execute(f"SELECT {', '.join(select_cols)} FROM [{table}]")

        col_list = ", ".join("[" + item[0] + "]" for item in used)
        placeholders = ", ".join("?" for _ in used)
        insert_sql = (
            f"INSERT INTO [dbo].[{table}] ({col_list}) VALUES ({placeholders})"
        )

        total = 0
        while True:
            batch = src_cur.fetchmany(BATCH_ROWS)
            if not batch:
                break
            rows = []
            for src_row in batch:
                values: list = [None] * len(used)
                for position, value in zip(positions, src_row):
                    values[position] = value
                row = []
                for index, item in enumerate(used):
                    db_col, file_col, key, default, converter = item
                    value = values[index]
                    if file_col is None:
                        value = default
                    elif value is not None and key:
                        value = value + offsets.get(key, 0)
                    if converter is not None:
                        value = converter(value)
                    row.append(value)
                rows.append(tuple(row))
            cur.executemany(insert_sql, rows)
            total += len(rows)
        src_cur.close()
        return total

    # ----- вспомогательное -----

    @staticmethod
    def _describe(report: TableReport) -> str:
        if report.error:
            return f"{report.name}: ошибка — {report.error}"
        mark = " (создана)" if report.created else ""
        return f"{report.name}: {report.rows} строк{mark}"

    @staticmethod
    def _road_name(conn, road_id) -> str:
        try:
            row = conn.execute(
                text("SELECT [Name] FROM dbo.Road WHERE ID_Road = :road"),
                {"road": road_id},
            ).first()
            return (row[0] or "").strip() if row else ""
        except Exception:
            return ""

    @staticmethod
    def _read_metadata(conn) -> dict[str, list[dict]]:
        """Колонки всех таблиц ``dbo`` по порядку следования."""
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

    def _columns_for(self, spec: SourceSpec, meta: dict) -> list[dict]:
        actual = meta.get(spec.name, [])
        if spec.columns is None:
            return list(actual)
        known = {c["name"] for c in actual}
        return [c for c in actual if c["name"] in spec.columns and known]

    def _copy_table(
            self, src, conn, cur, existing, spec, meta, road_id, actual_only, result,
    ) -> TableReport:
        report = TableReport(name=spec.name)
        try:
            if spec.name not in meta:
                result.warnings.append(f"{spec.name}: таблицы нет в БД, пропущено")
                return report

            columns = self._columns_for(spec, meta)
            if not columns:
                result.warnings.append(f"{spec.name}: не найдено колонок, пропущено")
                return report

            self._ensure_table(cur, existing, spec.name, columns, report)

            sql = spec.sql
            if spec.actual_filter and actual_only:
                sql += ACTUAL_FILTER

            col_list = ", ".join("[" + c["name"] + "]" for c in columns)
            placeholders = ", ".join("?" for _ in columns)
            insert_sql = (
                f"INSERT INTO [{spec.name}] ({col_list}) VALUES ({placeholders})"
            )

            result_set = src.execute(text(sql), {"road": road_id})
            while True:
                self._check_cancel()
                batch = result_set.fetchmany(BATCH_ROWS)
                if not batch:
                    break
                cur.executemany(
                    insert_sql,
                    [tuple(_normalize(v) for v in row) for row in batch],
                )
                report.rows += len(batch)
            return report
        except _Cancelled:
            raise
        except Exception as exc:  # не валим всю выгрузку из-за одной таблицы
            report.error = str(exc).strip().splitlines()[0][:300]
            try:
                conn.rollback()
            except Exception:
                pass
            return report

    @staticmethod
    def _ensure_table(cur, existing, name, columns, report: TableReport):
        """Создаёт таблицу в Access, если её ещё нет в шаблоне."""
        if name in existing:
            return
        ddl_cols = ",\n  ".join(
            f"[{c['name']}] {access_type(c['type'], c['len'], c['precision'], c['scale'])}"
            for c in columns
        )
        cur.execute(f"CREATE TABLE [{name}] (\n  {ddl_cols}\n)")
        existing.add(name)
        report.created = True


class SVPDWorker(QThread):
    """Поток выгрузки дороги (обёртка над ``SVPDService``)."""

    progress = Signal(int, int, str)
    done = Signal(object)  # ExportResult

    def __init__(self, engine, road_id, dest_path, actual_only=True):
        super().__init__()
        self.service = SVPDService(engine)
        self.service.progress.connect(self.progress)
        self.road_id = road_id
        self.dest_path = dest_path
        self.actual_only = actual_only

    def cancel(self):
        self.service.cancel()

    def run(self):
        try:
            result = self.service.export_road(
                self.road_id, self.dest_path, self.actual_only
            )
        except Exception as exc:
            result = ExportResult(path=Path(self.dest_path), road_id=self.road_id)
            result.warnings.append(str(exc).strip().splitlines()[0][:400])
            self.done.emit(result)
            return
        self.done.emit(result)


class SVPDImportWorker(QThread):
    """Поток загрузки одного файла СВПД в базу."""

    progress = Signal(int, int, str)
    done = Signal(object)  # ImportResult

    def __init__(self, engine, path, rename: bool = True):
        super().__init__()
        self.service = SVPDService(engine)
        self.service.progress.connect(self.progress)
        self.path = Path(path)
        self.rename = rename

    def run(self):
        try:
            result = self.service.import_file(self.path, rename=self.rename)
        except Exception as exc:
            result = ImportResult(path=self.path)
            result.error = _first_line(exc)
        self.done.emit(result)
