"""Конфигурация экспорта и импорта файлов СВПД."""

from pathlib import Path

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "resources" / "svpd_template.mdb"
BATCH_ROWS = 200
IMPORT_MAX_PATH = 100
IMPORT_STEPS = 3
ACCESS_DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
IMPORT_IGNORED_TABLES = ("Junction", "RelationWJ")
IMPORT_REQUIRED_TABLES = ("Road", "Way", "High", "Attribute", "Params", "Survey_Item")
IMPORT_CONVERTERS = {}

#: Фильтр актуальных атрибутов из представления SVPD.
ACTUAL_FILTER = (
    " AND (dbo.Attribute.ID_RegDate IN (SELECT ID_Date FROM dbo.GetIDDateSection(0, 1)))"
    " AND (dbo.Attribute.ID_DelDate IN (SELECT ID_Date FROM dbo.GetIDDateSection(1, 1))"
    " OR dbo.Attribute.ID_DelDate IS NULL)"
)
PROVIDER_ERROR_MARKERS = (
    "7302", "7303", "7412", "opendatasource", "ole db", "oledb",
    "microsoft.jet", "ace.oledb", "linked server", "связанного сервера",
    "поставщика ole db", "неопознанная ошиб",
)

#: Схема прямого импорта: таблица и набор кортежей с правилами соответствия колонок.
IMPORT_COLUMNS = {
    "Road": (
        ("ID_Road", "ID_Road", "Road", 0), ("Name", "Name", "", ""),
        ("ShName", "ShName", "", None), ("Code1", "Code1", "", None),
        ("Code2", "Code2", "", None), ("Type", "Type", "", None),
    ),
    "Way": (
        ("ID_Way", "ID_Way", "Way", 0), ("ID_Road", "ID_Road", "Road", 0),
        ("Description", "Description", "", None), ("Direction", "Direction", "", None),
    ),
    "High": (
        ("ID_High", "ID_High", "High", 0), ("ID_Way", "ID_Way", "Way", 0),
        ("Description", "Description", "", None), ("Start", "Start", "", None),
        ("Stop", "Stop", "", None), ("L0_X", "L0_X", "", None),
        ("L0_Y", "L0_Y", "", None), ("L0_Z", "L0_Z", "", None),
        ("Photo_Path", "Photo_Path", "", None),
    ),
    "Survey_Item": (
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("Moment", "Moment", "", None), ("Description", "Description", "", None),
        ("Direction", "Direction", "", 0), ("Folder", "Folder", "", ""),
        ("latitude", "latitude", "", 0.0), ("longitude", "longitude", "", 0.0),
        ("height", "height", "", None), ("Local_Camera_Data", "Local_Camera_Data", "", None),
        ("DataManager_version", "DataManager_version", "", None),
        ("GUID_trajectory", "GUID_trajectory", "", None), ("lane", "lane", "", None),
    ),
    "SurveySection": (
        ("ID_Section", "ID_Section", "Section", 0), ("ID_High", "ID_High", "High", 0),
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("L1_Survey", None, "", None), ("L2_Survey", None, "", None),
        ("Direction", "Direction", "", None), ("Lane", "lane", "", None),
    ),
    "Unit": (
        ("ID_Unit", "ID_Unit", "Unit", 0), ("ID_UnitParent", "ID_UnitParent", "", None),
        ("ID_UnitType", "ID_UnitType", "", 0),
        ("ID_Survey_Item", "ID_Survey_Item", "Survey_Item", 0),
        ("ID_Number", "ID_Number", "", 0), ("Name", "Name", "", None),
        ("HardwareName", "HardwareName", "", None), ("FileName", "FileName", "", None),
        ("Data", "Data", "", None), ("X", "X", "", 0.0), ("Y", "Y", "", 0.0),
        ("Z", "Z", "", None), ("course", "course", "", None),
        ("careen", "careen", "", None), ("tangage", "tangage", "", None),
        ("TimeOffset", "TimeOffset", "", None),
    ),
    "UnitParams": (
        ("ID_Unit", "ID_Unit", "Unit", 0), ("ID_UnitParamList", "ID_UnitParamList", "", 0),
        ("ParamValue", "ParamValue", "", ""),
    ),
    "Attribute": (
        ("ID_Attribute", "ID_Attribute", "Attribute", 0), ("ID_High", "ID_High", "High", 0),
        ("ID_Operator", "ID_Operator", "", 0), ("L1", "L1", "", 0), ("L2", "L2", "", 0),
        ("Moment", "Moment", "", None), ("Class_Attribute", "Class_Attribute", "", None),
        ("ID_Type_Attr", "ID_Type_Attr", "", None), ("ID_Format", "ID_Format", "", None),
        ("Status", "Status", "", None), ("Description", "Description", "", None),
        ("Image_Points", "Image_Points", "", None), ("Image_Counts", "Image_Counts", "", None),
        ("ID_RegDate", None, "", 1), ("ID_DelDate", None, "", None),
    ),
    "Params": (
        ("ID_Param", "ID_Param", "", 0), ("ID_Attribute", "ID_Attribute", "Attribute", 0),
        ("ID_List", "ID_List", "", None), ("ValueParam", "ValueParam", "", None),
        ("Suffix", "Suffix", "", None), ("ID_RegDate", None, "", 1),
    ),
    "Triangulation": (
        ("Lmin", "Lmin", "", None), ("Lmax", "Lmax", "", None),
        ("ID_High", "ID_High", "High", 0), ("ID_Object", "ID_Object", "Object", 0),
        ("Data", "Data", "", None),
    ),
}
IMPORT_ORDER = (
    "Road", "Way", "High", "Survey_Item", "SurveySection", "Unit",
    "UnitParams", "Attribute", "Params", "Triangulation",
)
IMPORT_MAX_KEYS = {
    "Road": ("Road", "ID_Road"), "Way": ("Way", "ID_Way"),
    "High": ("High", "ID_High"), "Attribute": ("Attribute", "ID_Attribute"),
    "Survey_Item": ("Survey_Item", "ID_Survey_Item"),
    "Section": ("SurveySection", "ID_Section"), "Unit": ("Unit", "ID_Unit"),
    "Object": ("Triangulation", "ID_Object"),
}
