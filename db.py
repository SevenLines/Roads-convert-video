"""Совестный слой для генераторов отчётов.

Генераторы (generators/, table_generators/) обращаются к `db.RoadsDB`,
как в отдельном проекте RoadReportsGenerator. Здесь этот класс работает
через уже открытый движок приложения.
"""
from sqlalchemy.orm import Session


class RoadsDB:
    """Подключение к базе, используемое генераторами отчётов."""

    engine = None

    @classmethod
    def configure(cls, engine):
        cls.engine = engine

    def session(self):
        if RoadsDB.engine is None:
            raise RuntimeError(
                "RoadsDB.engine не задан — вызовите RoadsDB.configure(engine)."
            )
        return Session(RoadsDB.engine)
