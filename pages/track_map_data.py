"""Совместимый импорт загрузчика треков.

Доменная логика перенесена в ``services.track_service``, а SQL-запросы —
в ``repositories.track_repository``. Модуль оставлен для старых импортов.
"""

from services.track_service import ATTR_TYPE_TRAJECTORY, TrackDataLoader

__all__ = ["TrackDataLoader", "ATTR_TYPE_TRAJECTORY"]
