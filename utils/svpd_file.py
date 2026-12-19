"""Проверка и базовые преобразования файлов СВПД."""

from pathlib import Path

import pyodbc

ACCESS_DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
IMPORT_REQUIRED_TABLES = ("Road", "Way", "High", "Attribute", "Params", "Survey_Item")
IMPORT_IGNORED_TABLES = ("Junction", "RelationWJ")


def inspect_svpd_file(path):
    """Читает файл СВПД через Access ODBC: число строк таблиц и предупреждения."""
    counts = {}
    warnings = []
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

    missing = [table for table in IMPORT_REQUIRED_TABLES if table not in counts]
    if missing:
        warnings.append("в файле нет таблиц: " + ", ".join(missing))
    if counts.get("Unit") == 0 and "Unit" not in missing:
        warnings.append(
            "таблица Unit в файле пуста — Survey_Item пойдёт по старой ветке "
            "импорта (ID_Survey/ID_Team/Video_Name), возможна ошибка"
        )
    ignored = [table for table in IMPORT_IGNORED_TABLES if table in counts]
    if ignored:
        warnings.append(
            "процедура не переносит " + ", ".join(ignored)
            + " — эти данные останутся только в файле"
        )
    extra = [table for table in counts if table not in IMPORT_REQUIRED_TABLES]
    if extra:
        warnings.append(
            f"справочники ({len(extra)} табл.) не загружаются: дорога встанет "
            "на справочники базы"
        )
    return counts, warnings
