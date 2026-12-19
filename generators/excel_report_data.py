"""Получение данных Excel-отчётов по дороге."""

from db import RoadsDB
from models import High, Road, Way


class ExcelReportDataCollector:
    """Загружает дорогу, связанный High и данные выбранных таблиц."""

    def __init__(self, database_factory=None):
        self.database_factory = database_factory or RoadsDB

    def collect(self, road_id, report_classes):
        """Возвращает название, длину дороги и данные отчётных генераторов."""
        database = self.database_factory()
        with database.session() as session:
            road = session.query(Road).filter(Road.id == road_id).first()
            if road is None:
                raise ValueError(f"Дорога с ID {road_id} не найдена в базе")
            road_name = road.Name or f"ID {road_id}"
            road_length = road.get_length(session)[1]
            high = (
                session.query(High)
                .join(Way, Way.id == High.way_id)
                .filter(Way.road_id == road.id)
                .first()
            )
            if high is None:
                raise ValueError(f"У дороги «{road_name}» нет High — отчёт не строится")
            high_id = high.id

        report_data = []
        for report_class, sheet_name in report_classes:
            generator = report_class.table_generator_class(
                high_id, road, database, m_to=road_length,
            )
            report_data.append((report_class, sheet_name, generator._get_raw_data()))
        return road_name, road_length, report_data
