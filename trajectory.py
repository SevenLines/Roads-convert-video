import math
import struct
from pathlib import Path

from sqlalchemy import select

from models.survey_item import SurveyItem

# Local_Camera_Data: заголовок 68 байт, далее 6 колонок по N double (N = (len-69)//48):
# [2] — широта (рад), [3] — долгота (рад); остальные колонки нулевые/служебные.
# Шаг эпохи 0.01 с (100 Гц).
HEADER_SIZE = 68
EPOCH_DT = 0.01


def decode_track(blob):
    n = (len(blob) - HEADER_SIZE - 1) // 48
    if n <= 0:
        return []
    lat = struct.unpack_from(f"<{n}d", blob, HEADER_SIZE + 16 * n)
    lon = struct.unpack_from(f"<{n}d", blob, HEADER_SIZE + 24 * n)
    return [(i * EPOCH_DT, math.degrees(lat[i]), math.degrees(lon[i])) for i in range(n)]


def export_trajectory(engine, survey_id, road_name, desc, path):
    with engine.connect() as conn:
        stmt = select(SurveyItem.Local_Camera_Data, SurveyItem.Folder).where(
            SurveyItem.ID_Survey_Item == survey_id
        )
        row = conn.execute(stmt).one()
        blob, folder = row.Local_Camera_Data, row.Folder
    rows = decode_track(blob) if blob else []
    lines = [
        f"# Дорога: {road_name}",
        f"# Съёмка: ID {survey_id}, {desc}",
        f"# Папка: {folder}",
        f"# Источник: Survey_Item.Local_Camera_Data (SQL Server), {len(rows)} эпох, шаг {EPOCH_DT} с",
        "",
        "# time_s lat_deg lon_deg",
    ]
    lines += [f"{t:.2f} {lat:.8f} {lon:.8f}" for t, lat, lon in rows]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows)