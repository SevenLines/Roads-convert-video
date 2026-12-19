"""Типы и преобразования данных между SQL Server и Access СВПД."""

import uuid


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
        p = max(1, min(p, 28))
        s = max(0, min(s, p))
        return f"DECIMAL({p},{s})"
    if t in ("money", "smallmoney"):
        return "CURRENCY"
    if t in ("char", "varchar", "nchar", "nvarchar", "sysname"):
        n = char_len if char_len is not None else 255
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


def normalize(value):
    """Приводит значения pyodbc к типам, принимаемым драйвером Access."""
    if isinstance(value, uuid.UUID):
        return str(value).upper()
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, bytearray):
        return bytes(value)
    return value


def svpd_bytes(value):
    """Нормализует бинарные значения, прочитанные из Access."""
    if value is None:
        return None
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace") if value else None
    return value


def svpd_guid(value):
    """Преобразует пустые строки GUID из файла в NULL."""
    if value is None:
        return None
    return str(value).strip() or None


IMPORT_CONVERTERS = {
    "Image_Points": svpd_bytes,
    "Image_Counts": svpd_bytes,
    "Local_Camera_Data": svpd_bytes,
    "Data": svpd_bytes,
    "GUID_trajectory": svpd_guid,
}
