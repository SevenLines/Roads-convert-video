import math

from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import relationship, synonym

from models.attribute import Attribute
from models.base import Base
from models.survey_item import SurveyItem
from models.survey_section import SurveySection

# Радиус Земли для перевода метров в градусы
R_EARTH = 6371000.0
M_PER_DEG_LAT = R_EARTH * math.pi / 180.0

# Больше этого ось к треку не двигаем: значит трек не от этой дороги
MAX_SHIFT_M = 300.0


def _thin(points, limit):
    """Прореживает точки до ~limit штук (конец отрезка сохраняется)."""
    if len(points) <= limit:
        return list(points)
    step = len(points) // limit
    result = points[::step]
    if result[-1] != points[-1]:
        result.append(points[-1])
    return result


def _median(values):
    values = sorted(values)
    n = len(values)
    if not n:
        return 0.0
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2.0


def _shift_to_track(axis, track):
    """Медианный сдвиг (dx, dy) оси к ближайшим точкам трека, в метрах."""
    dx, dy = [], []
    for x, y in axis:
        nearest = min(track, key=lambda c: (c[0] - x) ** 2 + (c[1] - y) ** 2)
        if math.hypot(nearest[0] - x, nearest[1] - y) <= MAX_SHIFT_M:
            dx.append(nearest[0] - x)
            dy.append(nearest[1] - y)
    if not dx:
        return None
    return _median(dx), _median(dy)


def align_to_track(points, track):
    """Совмещает точки съёмки с GPS-треком камеры параллельным переносом.

    Точки атрибута лежат в локальной системе съёмки (x — восток, y — север),
    привязанной к общей точке проекта. У импортированных дорог эта база
    отличается от реальной на десятки метров, из-за чего линия «съезжает»
    с карты. Поворот и масштаб не нужны — смещение чисто поступательное,
    поэтому подбираем только сдвиг (упрощённый translation-only ICP).

    :param points: [(lat, lng), ...] — исходные точки
    :param track: [(t, lat, lon), ...] — трек камеры (decode_track)
    :return: сдвинутые точки (или исходные, если совместить не вышло)
    """
    if len(points) < 2 or len(track) < 2:
        return list(points)

    lat0, lng0 = points[0]
    m_per_deg_lng = M_PER_DEG_LAT * math.cos(math.radians(lat0))

    def to_xy(lat, lng):
        return (lng - lng0) * m_per_deg_lng, (lat - lat0) * M_PER_DEG_LAT

    axis = _thin([to_xy(lat, lng) for lat, lng in points], 40)
    cam = _thin([to_xy(t[1], t[2]) for t in track], 600)

    def median_dist(shift):
        return _median([
            min(math.hypot(x + shift[0] - cx, y + shift[1] - cy) for cx, cy in cam)
            for x, y in axis
        ])

    shift_x = shift_y = 0.0
    for _ in range(5):
        step = _shift_to_track([(x + shift_x, y + shift_y) for x, y in axis], cam)
        if step is None:
            return list(points)
        shift_x += step[0]
        shift_y += step[1]
        if math.hypot(step[0], step[1]) < 1.0:
            break

    # Двигаем, только если точки действительно стали ближе к треку
    if math.hypot(shift_x, shift_y) > MAX_SHIFT_M:
        return list(points)
    if median_dist((shift_x, shift_y)) >= median_dist((0.0, 0.0)):
        return list(points)
    d_lat = shift_y / M_PER_DEG_LAT
    d_lng = shift_x / m_per_deg_lng
    return [(lat + d_lat, lng + d_lng) for lat, lng in points]


def get_track(surveys):
    """Первая съёмка из списка, у которой есть GPS-трек камеры: (съёмка, трек)."""
    from trajectory import decode_track

    for survey in surveys:
        track = decode_track(survey.Local_Camera_Data) if survey.Local_Camera_Data else []
        if len(track) > 1:
            return survey, track
    return None, []


class Road(Base):
    """Дорога."""
    __tablename__ = "Road"
    __table_args__ = {"schema": "dbo"}

    ID_Road = Column("ID_ROAD", Integer, primary_key=True)
    Name = Column("Name", String)

    # имя, которым пользуются генераторы отчётов
    id = synonym("ID_Road")

    # связи
    ways = relationship("Way", back_populates="road", viewonly=True)

    def get_main_axe(self, session):
        """Главная ось дороги (атрибут типа 0303)."""
        return (
            Attribute.query_by_road(session, self.ID_Road)
            .filter(Attribute.ID_Type_Attr == "0303")
            .first()
        )

    def get_length(self, session):
        """Длина дороги в метрах: (0, длина)."""
        axe = self.get_main_axe(session)
        if axe is None:
            return 0, 0
        return 0, axe.L2 - axe.L1

    def get_main_axe_coordinates(self, session):
        """Координаты главной оси для карты: [{'lat': ..., 'lng': ...}, ...].

        Точки оси переводятся из локальных метров съёмки в градусы от общей
        базы проекта (Survey_Item), а затем совмещаются с GPS-треком камеры
        того же заезда — так ось попадает в реальные координаты.
        """
        axe = self.get_main_axe(session)
        if axe is None:
            return []

        surveys = (
            session.query(SurveyItem)
            .join(
                SurveySection,
                SurveySection.ID_Survey_Item == SurveyItem.ID_Survey_Item,
            )
            .filter(SurveySection.ID_High == axe.ID_High)
            .all()
        )
        if not surveys:
            return []

        # База привязки и GPS-трек берутся из одной съёмки: сначала ищем ту,
        # где есть трек камеры, иначе — любую с заполненными координатами
        survey, track = get_track(surveys)
        if survey is None:
            survey = next(
                (i for i in surveys if i.latitude is not None and i.longitude is not None),
                None,
            )
        if survey is None:
            return []

        # в Survey_Item координаты хранятся в радианах
        lat0 = math.degrees(survey.latitude)
        lng0 = math.degrees(survey.longitude)
        m_per_deg_lng = M_PER_DEG_LAT * math.cos(math.radians(lat0))

        points = [
            (lat0 + point.y / M_PER_DEG_LAT, lng0 + point.x / m_per_deg_lng)
            for point in axe.points
        ]
        points = align_to_track(points, track)
        return [{"lat": lat, "lng": lng} for lat, lng in points]
