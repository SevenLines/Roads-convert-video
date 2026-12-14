"""Запросы по дорогам и их съёмкам — SQL отдельно от интерфейса."""

from dataclasses import dataclass

from sqlalchemy import select

from models.high import High
from models.road import Road
from models.survey_item import SurveyItem
from models.survey_section import SurveySection
from models.way import Way


@dataclass(frozen=True)
class SurveyRow:
    """Съёмка (Survey_Item) отмеченной дороги с папкой видео."""

    road_id: int
    road_name: str
    description: str
    folder: str
    survey_id: int

    @property
    def caption(self):
        """Подпись съёмки для списка: описание или прочерк."""
        return self.description or "—"


class RoadsRepository:
    """Чтение дорог и съёмок (join Survey_Item -> ... -> Road) в одном месте."""

    def __init__(self, engine):
        self.engine = engine

    def _fetch(self, stmt):
        with self.engine.connect() as conn:
            return conn.execute(stmt).all()

    def list_roads(self):
        """Все дороги: [(ID, название)] по алфавиту."""
        return self._fetch(select(Road.ID_Road, Road.Name).order_by(Road.Name))

    def surveys(self, road_ids):
        """Съёмки дорог, у которых есть папка видео; без повторов."""
        ids = [road_id for road_id in road_ids if road_id is not None]
        if not ids:
            return []
        stmt = (
            select(
                Road.ID_Road,
                Road.Name,
                SurveyItem.Description,
                SurveyItem.Folder,
                SurveyItem.ID_Survey_Item,
            )
            .select_from(SurveyItem)
            .join(
                SurveySection,
                SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item,
            )
            .join(High, High.ID_High == SurveySection.ID_High)
            .join(Way, Way.ID_Way == High.ID_Way)
            .join(Road, Road.ID_Road == Way.ID_Road)
            .where(Road.ID_Road.in_(ids))
        )
        seen = set()
        result = []
        for road_id, road_name, desc, folder, survey_id in self._fetch(stmt):
            if not folder:
                continue
            key = (road_id, desc, folder, survey_id)
            if key in seen:
                continue
            seen.add(key)
            result.append(SurveyRow(road_id, road_name, desc, folder, survey_id))
        return result

    def surveys_by_road(self, road_ids):
        """Съёмки по дорогам: {ID: [(подпись, папка, id)]}."""
        grouped = {}
        for row in self.surveys(road_ids):
            grouped.setdefault(row.road_id, []).append(
                (row.caption, row.folder, row.survey_id)
            )
        return grouped

    def video_tasks(self, road_ids):
        """Задачи конвертации: [(дорога, описание, папка)] без повторов."""
        return list(
            dict.fromkeys(
                (row.road_name, row.description or "", row.folder)
                for row in self.surveys(road_ids)
            )
        )

    def roads_by_ids(self, road_ids):
        """Дороги по списку ID: [(ID, название)] в порядке road_ids."""
        ids = list(road_ids)
        if not ids:
            return []
        stmt = select(Road.ID_Road, Road.Name).where(Road.ID_Road.in_(ids))
        names = {road_id: name or "" for road_id, name in self._fetch(stmt)}
        return [(road_id, names.get(road_id, "")) for road_id in ids]

    def report_roads(self, road_ids):
        """Дороги, по которым можно построить отчёт (Road -> Way -> High)."""
        ids = list(road_ids)
        if not ids:
            return []
        stmt = (
            select(Road.ID_Road, Road.Name)
            .select_from(Road)
            .join(Way, Way.ID_Road == Road.ID_Road)
            .join(High, High.ID_Way == Way.ID_Way)
            .where(Road.ID_Road.in_(ids))
            .distinct()
            .order_by(Road.Name)
        )
        return self._fetch(stmt)
