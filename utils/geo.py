"""Геометрия маршрута: переводы координат, расстояния и положение точки на пути."""

import math
import struct


class GeoMath:
    """Плоская геометрия в метрах и градусах вокруг базы съёмки.

    Все расчёты маршрута ведутся в локальной плоскости: на масштабе дороги
    (десятки километров) достаточно линейного перевода градусов в метры,
    поворот и эллипсоид не нужны.
    """

    # Метров в одном градусе широты
    M_PER_DEG_LAT = 111320.0
    # Точка дальше этого от базы съёмки — мусор в Image_Points
    MAX_COORD_M = 1e6

    # Формат Image_Points из [dbo].[Attribute]:
    #   маркер (4 байта) + 5 doubles (40 байт) = 44 байта на запись
    #   double[0] = X (метры, восток), double[1] = Y (метры, север),
    #   double[2] = Z (высота), double[3] = L (пикетаж) — смещения от базы съёмки.
    # Маркер у разных съёмок разный (DB, DC, DA, 1B8), поэтому по нему не фильтруем.
    RECORD_SIZE = 44
    HEADER_SIZE = 4
    COLS = 5
    X_IDX = 0
    Y_IDX = 1

    @classmethod
    def decode_image_points(cls, blob):
        """Декодирует Image_Points из Attribute -> список (X, Y) в метрах."""
        if not blob or len(blob) < cls.RECORD_SIZE:
            return []
        result = []
        for i in range(len(blob) // cls.RECORD_SIZE):
            off = i * cls.RECORD_SIZE
            values = struct.unpack_from(f"<{cls.COLS}d", blob, off + cls.HEADER_SIZE)
            x, y = values[cls.X_IDX], values[cls.Y_IDX]
            # отбрасываем мусор: точки дальше 1000 км от базы съёмки не бывает
            if (
                    math.isfinite(x) and math.isfinite(y)
                    and abs(x) < cls.MAX_COORD_M and abs(y) < cls.MAX_COORD_M
            ):
                result.append((x, y))
        return result

    @classmethod
    def m_per_deg_lon(cls, lat):
        """Метров в одном градусе долготы на широте ``lat``."""
        return cls.M_PER_DEG_LAT * math.cos(math.radians(lat))

    @classmethod
    def xy_to_latlon(cls, points_xy, base_lat, base_lon):
        """Переводит список (X, Y) метров в список (lat, lon)."""
        m_per_deg_lon = cls.m_per_deg_lon(base_lat)
        return [
            (base_lat + y / cls.M_PER_DEG_LAT, base_lon + x / m_per_deg_lon)
            for x, y in points_xy
        ]

    @classmethod
    def meters_between(cls, lat1, lon1, lat2, lon2):
        """Расстояние (м) между двумя точками в градусах."""
        dlat = (lat2 - lat1) * cls.M_PER_DEG_LAT
        dlon = (lon2 - lon1) * cls.m_per_deg_lon((lat1 + lat2) / 2)
        return math.hypot(dlat, dlon)

    @classmethod
    def cumulative_distance(cls, points):
        """Накопленное расстояние (м) вдоль точек [(lat, lon)]."""
        cum = [0.0]
        total = 0.0
        for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
            total += cls.meters_between(lat1, lon1, lat2, lon2)
            cum.append(total)
        return cum

    @classmethod
    def densify(cls, points, step_m=2.0):
        """Досыпает точки между вершинами маршрута (шаг ~``step_m`` метров).

        Вершин у оси дороги немного (десятки на километр): если водить маркер
        только по ним, он прыгает через десятки метров. Линейная интерполяция
        даёт плавное движение, длина маршрута при этом не меняется.
        """
        if len(points) < 2:
            return list(points)
        result = [points[0]]
        for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
            steps = max(1, int(cls.meters_between(lat1, lon1, lat2, lon2) // step_m))
            for i in range(1, steps + 1):
                f = i / steps
                result.append((lat1 + (lat2 - lat1) * f, lon1 + (lon2 - lon1) * f))
        return result

    @staticmethod
    def format_distance(meters):
        """Метры -> «1 км 234 м» (км показываем только когда он есть)."""
        meters = max(0.0, float(meters or 0.0))
        km, m = divmod(int(round(meters)), 1000)
        if km:
            return f"{km} км {m} м"
        return f"{m} м"


class TrackAlign:
    """Совмещение точек съёмки с GPS-треком камеры (translation-only ICP).

    Точки атрибута лежат в локальной системе съёмки (x — восток, y — север),
    привязанной к общей точке проекта. У импортированных дорог эта база
    отличается от реальной на десятки метров, из-за чего линия «съезжает»
    с карты. Поворот и масштаб не нужны — смещение чисто поступательное,
    поэтому подбирается только сдвиг.
    """

    # Радиус Земли для перевода метров в градусы
    R_EARTH = 6371000.0
    M_PER_DEG_LAT = R_EARTH * math.pi / 180.0

    # Больше этого ось к треку не двигаем: значит трек не от этой дороги
    MAX_SHIFT_M = 300.0
    # Сколько точек оси и трека участвует в подборе сдвига
    AXIS_POINTS = 40
    TRACK_POINTS = 600
    ITERATIONS = 5

    @staticmethod
    def thin(points, limit):
        """Прореживает точки до ~limit штук (конец отрезка сохраняется)."""
        if len(points) <= limit:
            return list(points)
        step = len(points) // limit
        result = points[::step]
        if result[-1] != points[-1]:
            result.append(points[-1])
        return result

    @staticmethod
    def median(values):
        """Медиана списка (0.0 для пустого)."""
        values = sorted(values)
        n = len(values)
        if not n:
            return 0.0
        mid = n // 2
        return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2.0

    @classmethod
    def to_xy(cls, lat, lon, base_lat, base_lon):
        """Точка в локальных метрах (x — восток, y — север) от базы съёмки."""
        m_per_deg_lon = cls.M_PER_DEG_LAT * math.cos(math.radians(base_lat))
        return (lon - base_lon) * m_per_deg_lon, (lat - base_lat) * cls.M_PER_DEG_LAT

    @classmethod
    def shift_to_track(cls, axis, track):
        """Медианный сдвиг (dx, dy) оси к ближайшим точкам трека, в метрах."""
        dx, dy = [], []
        for x, y in axis:
            nearest = min(track, key=lambda c: (c[0] - x) ** 2 + (c[1] - y) ** 2)
            if math.hypot(nearest[0] - x, nearest[1] - y) <= cls.MAX_SHIFT_M:
                dx.append(nearest[0] - x)
                dy.append(nearest[1] - y)
        if not dx:
            return None
        return cls.median(dx), cls.median(dy)

    @classmethod
    def median_dist(cls, axis, cam, shift):
        """Медианное расстояние (м) от сдвинутой оси до точек трека."""
        return cls.median([
            min(math.hypot(x + shift[0] - cx, y + shift[1] - cy) for cx, cy in cam)
            for x, y in axis
        ])

    @classmethod
    def align(cls, points, track):
        """Совмещает точки съёмки с GPS-треком параллельным переносом.

        :param points: [(lat, lng), ...] — исходные точки
        :param track: [(t, lat, lon), ...] — трек камеры (Trajectory.decode)
        :return: сдвинутые точки (или исходные, если совместить не вышло)
        """
        if len(points) < 2 or len(track) < 2:
            return list(points)

        lat0, lng0 = points[0]
        m_per_deg_lng = cls.M_PER_DEG_LAT * math.cos(math.radians(lat0))

        axis = cls.thin(
            [cls.to_xy(lat, lng, lat0, lng0) for lat, lng in points], cls.AXIS_POINTS
        )
        cam = cls.thin(
            [cls.to_xy(t[1], t[2], lat0, lng0) for t in track], cls.TRACK_POINTS
        )

        shift_x = shift_y = 0.0
        for _ in range(cls.ITERATIONS):
            step = cls.shift_to_track([(x + shift_x, y + shift_y) for x, y in axis], cam)
            if step is None:
                return list(points)
            shift_x += step[0]
            shift_y += step[1]
            if math.hypot(step[0], step[1]) < 1.0:
                break

        # Двигаем, только если точки действительно стали ближе к треку
        if math.hypot(shift_x, shift_y) > cls.MAX_SHIFT_M:
            return list(points)
        if cls.median_dist(axis, cam, (shift_x, shift_y)) >= cls.median_dist(
                axis, cam, (0.0, 0.0)
        ):
            return list(points)
        d_lat = shift_y / cls.M_PER_DEG_LAT
        d_lng = shift_x / m_per_deg_lng
        return [(lat + d_lat, lng + d_lng) for lat, lng in points]

    @staticmethod
    def track_of(surveys):
        """Первая съёмка из списка с GPS-треком камеры: (съёмка, трек)."""
        from trajectory import Trajectory

        for survey in surveys:
            blob = survey.Local_Camera_Data
            track = Trajectory.decode(blob) if blob else []
            if len(track) > 1:
                return survey, track
        return None, []


class Route:
    """Маршрут: точки (lat, lon), накопленный вдоль них путь и его длина.

    Один класс на оба вида маршрута — трек камеры и точки Attribute/ось
    дороги: снаружи не нужно знать, откуда взялись точки, чтобы получить
    положение по доле пути или, наоборот, долю пути по координате.
    """

    # Насколько близко должна пройти точка нового маршрута к прежней
    # координате, чтобы считать её «тем же местом» при переключении заезда.
    # Дальше — маршруты не пересекаются, видео открывается с начала.
    DEFAULT_SNAP_M = 200.0

    def __init__(self, points=(), uniform=False):
        #: точки маршрута [(lat, lon)]
        self.points = list(points)
        #: true — точки равноценны, доля пути считается по их номеру
        #: (точки Attribute идут с одинаковым шагом после densify)
        self.uniform = uniform
        #: накопленное расстояние (м) до каждой точки и длина маршрута
        self.cum = GeoMath.cumulative_distance(self.points)
        self.total = self.cum[-1] if self.cum else 0.0

    @classmethod
    def from_rows(cls, rows):
        """Маршрут по траектории камеры [(t, lat, lon)]."""
        return cls([(lat, lon) for _t, lat, lon in rows])

    def is_empty(self):
        """Есть ли по чему вести маркер (точек нет — маршрута нет)."""
        return not self.points

    def point_at_fraction(self, frac):
        """Точка (lat, lon) на доле ``frac`` пройденного пути."""
        if not self.points:
            return None
        frac = max(0.0, min(1.0, float(frac)))
        if self.uniform or self.total <= 0:
            # Расстояний нет (стоянка на месте) или шаг точек одинаковый —
            # раскладываем по номерам точек
            idx = int(round(frac * (len(self.points) - 1)))
            return self.points[idx]
        target = frac * self.total
        lo, hi = 0, len(self.cum) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if self.cum[mid] < target:
                lo = mid + 1
            else:
                hi = mid
        idx = lo
        if idx > 0 and abs(self.cum[idx - 1] - target) <= abs(self.cum[idx] - target):
            idx -= 1
        return self.points[idx]

    def fraction_at_point(self, point, max_m=DEFAULT_SNAP_M):
        """Доля пройденного пути, ближайшая к координате ``point``.

        Нужна при переключении заезда: место, где остановился прежний заезд,
        ищется на новом маршруте — по нему открывается кадр видео вместо
        начала ролика. ``None`` — маршрута нет или он проходит далеко
        (дальше ``max_m``), тогда видео открывается с начала.
        """
        if point is None or not self.points:
            return None
        lat, lon = point
        if lat is None or lon is None:
            return None
        m_per_deg_lon = GeoMath.m_per_deg_lon(lat)
        best_idx = -1
        best_d2 = None
        for idx, (plat, plon) in enumerate(self.points):
            dlat = (plat - lat) * GeoMath.M_PER_DEG_LAT
            dlon = (plon - lon) * m_per_deg_lon
            d2 = dlat * dlat + dlon * dlon
            if best_d2 is None or d2 < best_d2:
                best_d2 = d2
                best_idx = idx
        if best_idx < 0 or best_d2 is None:
            return None
        if math.sqrt(best_d2) > max_m:
            return None
        if self.total > 0:
            return max(0.0, min(1.0, self.cum[best_idx] / self.total))
        if len(self.points) > 1:
            return best_idx / (len(self.points) - 1)
        return 0.0
