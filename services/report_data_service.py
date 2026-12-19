"""Подготовка данных для технических паспортов дорог."""

from repositories.roads_repository import RoadsRepository


class ReportDataService:
    """Получает строки дорог, пригодных для генерации отчёта."""

    def __init__(self, engine, repository=None):
        self.repository = repository or RoadsRepository(engine)

    def roads(self, road_ids):
        """Возвращает дороги с High в исходном порядке репозитория."""
        return self.repository.report_roads(road_ids)
