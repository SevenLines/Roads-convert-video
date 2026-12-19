"""GPS-траектория камеры из Survey_Item.Local_Camera_Data: разбор и выгрузка.

Модуль не знает об окнах приложения: принимает бинарный blob из базы или
движок SQLAlchemy и возвращает точки траектории / пишет текстовый файл,
который читают карта и отчёты.
"""

import math
import struct
from pathlib import Path

from sqlalchemy import select

from models.survey_item import SurveyItem


class Trajectory:
    """Траектория камеры: бинарный формат Local_Camera_Data и его выгрузка.

    Формат: заголовок 68 байт, далее 6 колонок по N double
    (N = (len − 69) // 48): [2] — широта (рад), [3] — долгота (рад);
    остальные колонки нулевые/служебные. Шаг эпохи 0.01 с (100 Гц).
    """

    HEADER_SIZE = 68
    EPOCH_DT = 0.01
    COLUMNS = 6

    @classmethod
    def origin(cls, blob):
        """Локальное начало (X0, Y0) из заголовка blob; None, если невалидно.

        X0/Y0 лежат в той же системе координат проекта, что и точки оси
        дороги (Attribute.Image_Points), и соответствуют первой эпохе трека.
        """
        if not blob or len(blob) < cls.HEADER_SIZE:
            return None
        x0, y0 = struct.unpack_from("<2d", blob, 12)
        if not (math.isfinite(x0) and math.isfinite(y0)):
            return None
        return x0, y0

    @classmethod
    def anchor(cls, blob, rows):
        """Якорь перевода локальных xy в градусы: (lat, lon, X0, Y0) или None.

        Линейный перевод xy от базовой станции Survey_Item верен только
        рядом с ней: у импортированных дорог база в сотнях километров, и
        ось уезжает на километры. Поэтому точки откладываем от первой эпохи
        трека, которой соответствует начало (X0, Y0) из заголовка.
        """
        origin = cls.origin(blob)
        if origin and rows:
            return rows[0][1], rows[0][2], origin[0], origin[1]
        return None

    @classmethod
    def decode(cls, blob):
        """Точки траектории ``[(t, lat, lon), ...]`` из бинарного blob."""
        n = (len(blob) - cls.HEADER_SIZE - 1) // (8 * cls.COLUMNS)
        if n <= 0:
            return []
        lat = struct.unpack_from(f"<{n}d", blob, cls.HEADER_SIZE + 16 * n)
        lon = struct.unpack_from(f"<{n}d", blob, cls.HEADER_SIZE + 24 * n)
        return [
            (i * cls.EPOCH_DT, math.degrees(lat[i]), math.degrees(lon[i]))
            for i in range(n)
        ]

    @staticmethod
    def rows(decoded):
        """Строки файла траектории: время и координаты по эпохам."""
        return [f"{t:.2f} {lat:.8f} {lon:.8f}" for t, lat, lon in decoded]

    @classmethod
    def export(cls, engine, survey_id, road_name, desc, path):
        """Пишет текстовый файл траектории съёмки; возвращает число точек."""
        with engine.connect() as conn:
            stmt = select(SurveyItem.Local_Camera_Data, SurveyItem.Folder).where(
                SurveyItem.ID_Survey_Item == survey_id
            )
            row = conn.execute(stmt).one()
            blob, folder = row.Local_Camera_Data, row.Folder
        epochs = cls.decode(blob) if blob else []
        lines = [
            f"# Дорога: {road_name}",
            f"# Съёмка: ID {survey_id}, {desc}",
            f"# Папка: {folder}",
            f"# Источник: Survey_Item.Local_Camera_Data (SQL Server), "
            f"{len(epochs)} эпох, шаг {cls.EPOCH_DT} с",
            "",
            "# time_s lat_deg lon_deg",
        ]
        lines += cls.rows(epochs)
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return len(epochs)
