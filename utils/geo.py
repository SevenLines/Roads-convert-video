"""Географические расчеты, подгонка оси и навигация по маршруту."""

import math
import struct


class GeoMath:
    """Географические преобразования и вычисления расстояний."""

    EARTH_RADIUS_M = 6371008.8

    # Формат Image_Points из [dbo].[Attribute]:
    #   маркер (4 байта) + 5 doubles (40 байт) = 44 байта на запись,
    #   в конце blob может идти завершающий байт.
    #   double[0] = X (метры, восток), double[1] = Y (метры, север),
    #   double[2] = Z (высота), double[3] = L (пикетаж).
    IMAGE_POINT_SIZE = 44
    IMAGE_POINT_HEADER = 4
    # Точка дальше этого от базы съёмки — мусор в Image_Points
    MAX_COORD_M = 1e6

    @classmethod
    def decode_image_points(cls, blob):
        """Декодирует Image_Points в пары координат X/Y.

        Основной формат Attribute.Image_Points — записи по 44 байта
        (маркер и пять doubles: X, Y, Z, пикетаж, угол), в конце blob
        может быть завершающий байт. Старый формат со счётчиком и парами
        double по 16 байт оставлен запасным вариантом.
        """
        if not blob:
            return []
        if isinstance(blob, memoryview):
            blob = blob.tobytes()
        if isinstance(blob, str):
            try:
                blob = bytes.fromhex(blob)
            except ValueError:
                return []
        if not isinstance(blob, (bytes, bytearray)):
            return []
        data = bytes(blob)
        points = cls._decode_image_points_records(data)
        if points:
            return points
        return cls._decode_image_points_pairs(data)

    @classmethod
    def _decode_image_points_records(cls, data):
        """Разбирает записи Image_Points по 44 байта: маркер + 5 doubles."""
        if len(data) < cls.IMAGE_POINT_SIZE:
            return []
        # У записей фиксированный размер, поэтому длина blob должна быть
        # кратна 44 (допускается один завершающий байт в конце).
        if len(data) % cls.IMAGE_POINT_SIZE not in (0, 1):
            return []
        result = []
        for offset in range(0, len(data) - cls.IMAGE_POINT_SIZE + 1,
                            cls.IMAGE_POINT_SIZE):
            try:
                values = struct.unpack_from(
                    "<5d", data, offset + cls.IMAGE_POINT_HEADER
                )
            except struct.error:
                break
            x, y = values[0], values[1]
            # отбрасываем мусор: точки дальше 1000 км от базы съёмки не бывает
            if (math.isfinite(x) and math.isfinite(y)
                    and abs(x) < cls.MAX_COORD_M
                    and abs(y) < cls.MAX_COORD_M):
                result.append((x, y))
        return result

    @classmethod
    def _decode_image_points_pairs(cls, data):
        """Запасной разбор: счётчик точек и пары double по 16 байт."""
        if len(data) < 4:
            return []
        count = struct.unpack_from("<I", data, 0)[0]
        if count > (len(data) - 4) // 16:
            # Альтернативный формат может не содержать счетчик точек.
            count = len(data) // 16
            offset = 0
        else:
            offset = 4
        result = []
        for index in range(count):
            try:
                x, y = struct.unpack_from("<dd", data, offset + index * 16)
            except struct.error:
                break
            if math.isfinite(x) and math.isfinite(y):
                result.append((x, y))
        return result

    @classmethod
    def m_per_deg_lon(cls, lat):
        return 111320.0 * math.cos(math.radians(lat))

    @classmethod
    def xy_to_latlon(cls, points_xy, base_lat, base_lon):
        """Переводит локальные метры X/Y в широту/долготу относительно опоры."""
        lon_scale = cls.m_per_deg_lon(base_lat)
        if abs(lon_scale) < 1e-9:
            return []
        return [(base_lat + y / 110574.0, base_lon + x / lon_scale) for x, y in points_xy]

    @classmethod
    def meters_between(cls, lat1, lon1, lat2, lon2):
        """Расстояние между координатами по формуле гаверсинуса, в метрах."""
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * cls.EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))

    @classmethod
    def cumulative_distance(cls, points):
        """Массив накопленного пути для последовательности широты/долготы."""
        if not points:
            return []
        cumulative = [0.0]
        for prev, point in zip(points, points[1:]):
            cumulative.append(cumulative[-1] + cls.meters_between(*prev, *point))
        return cumulative

    @classmethod
    def densify(cls, points, step_m=2.0):
        """Интерполирует точки пути с приблизительно заданным шагом в метрах."""
        if len(points) < 2 or step_m <= 0:
            return list(points)
        result = [points[0]]
        for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
            distance = cls.meters_between(lat1, lon1, lat2, lon2)
            parts = max(1, int(math.ceil(distance / step_m)))
            for index in range(1, parts + 1):
                result.append((lat1 + (lat2 - lat1) * index / parts,
                               lon1 + (lon2 - lon1) * index / parts))
        return result

    @staticmethod
    def format_distance(meters):
        """Форматирует расстояние в привычный вид километры/метры."""
        meters = max(0, int(round(meters)))
        km, remainder = divmod(meters, 1000)
        return f"{km} км {remainder} м" if km else f"{remainder} м"


class TrackAlign:
    """Подгонка линии атрибута к измеренной траектории камеры."""

    MAX_SHIFT_M = 100.0
    M_PER_DEG_LAT = 110574.0
    # Сколько точек трека брать для поиска ближайшей: на плотных GPS-треках
    # (десятки тысяч точек) попарный перебор всех точек занимает секунды
    # и подвешивает интерфейс при выборе дороги.
    MAX_DIST_POINTS = 3000

    @classmethod
    def sample(cls, points, limit):
        """Прореживает последовательность точек, сохраняя последнюю."""
        if len(points) <= limit:
            return points
        stride = math.ceil(len(points) / limit)
        result = list(points[::stride])
        if result[-1] != points[-1]:
            result.append(points[-1])
        return result

    @staticmethod
    def thin(points, limit):
        if len(points) <= limit:
            return list(points)
        stride = math.ceil(len(points) / limit)
        result = list(points[::stride])
        if result[-1] != points[-1]:
            result.append(points[-1])
        return result

    @staticmethod
    def median(values):
        if not values:
            return 0.0
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[middle]
        return (ordered[middle - 1] + ordered[middle]) / 2

    @staticmethod
    def to_xy(lat, lon, base_lat, base_lon):
        return ((lon - base_lon) * GeoMath.m_per_deg_lon(base_lat),
                (lat - base_lat) * TrackAlign.M_PER_DEG_LAT)

    @classmethod
    def shift_to_track(cls, axis, track):
        if not axis or not track:
            return 0.0, 0.0
        base_lat, base_lon = track[0][1], track[0][2]
        track_xy = [cls.to_xy(row[1], row[2], base_lat, base_lon) for row in track]
        axis_xy = [cls.to_xy(lat, lon, base_lat, base_lon) for lat, lon in axis]
        dx = cls.median([x for x, _ in track_xy]) - cls.median([x for x, _ in axis_xy])
        dy = cls.median([y for _, y in track_xy]) - cls.median([y for _, y in axis_xy])
        return (dx, dy) if math.hypot(dx, dy) <= cls.MAX_SHIFT_M else (0.0, 0.0)

    @classmethod
    def median_dist(cls, axis, cam, shift=(0.0, 0.0)):
        if not axis or not cam:
            return float("inf")
        base_lat, base_lon = cam[0][1], cam[0][2]
        axis_xy = [cls.to_xy(lat, lon, base_lat, base_lon) for lat, lon in axis]
        camera_xy = [cls.to_xy(row[1], row[2], base_lat, base_lon)
                     for row in cls.sample(cam, cls.MAX_DIST_POINTS)]
        distances = [min(math.hypot(x + shift[0] - tx, y + shift[1] - ty)
                         for tx, ty in camera_xy) for x, y in axis_xy]
        return cls.median(distances)

    @classmethod
    def align(cls, points, track):
        """Сдвигает ось к треку, если сдвиг мал и заметно улучшает совпадение."""
        if len(points) < 2 or len(track) < 2:
            return points
        shift = cls.shift_to_track(points, track)
        if shift == (0.0, 0.0):
            return points
        before = cls.median_dist(points, track)
        shifted = cls._apply_shift(points, shift, track[0][1], track[0][2])
        after = cls.median_dist(shifted, track)
        return points if after >= before * 0.7 else shifted

    @staticmethod
    def _apply_shift(points, shift, base_lat, base_lon):
        dx, dy = shift
        lon_scale = GeoMath.m_per_deg_lon(base_lat)
        if abs(lon_scale) < 1e-9:
            return points
        return [(lat + dy / TrackAlign.M_PER_DEG_LAT, lon + dx / lon_scale)
                for lat, lon in points]

    @staticmethod
    def track_of(surveys):
        """Выбирает съемку с траекторией и декодирует ее GPS-точки."""
        from trajectory import Trajectory

        for survey in surveys:
            rows = Trajectory.decode(survey.Local_Camera_Data)
            if rows:
                return survey, rows
        return None, []


class Route:
    """Маршрут с накопленными расстояниями для навигации по доле пути."""

    DEFAULT_SNAP_M = 500.0

    def __init__(self, points=(), uniform=False):
        self.points = list(points)
        self.uniform = uniform
        self.cumulative = self._cumulative()
        self.total = self.cumulative[-1] if self.cumulative else 0.0

    @classmethod
    def from_rows(cls, rows):
        return cls([(row[1], row[2]) for row in rows])

    def _cumulative(self):
        if self.uniform:
            return [float(index) for index in range(len(self.points))]
        return GeoMath.cumulative_distance(self.points)

    def is_empty(self):
        return len(self.points) < 2 or self.total <= 0

    def point_at_fraction(self, frac):
        if self.is_empty():
            return None
        target = max(0.0, min(1.0, float(frac))) * self.total
        for index in range(1, len(self.cumulative)):
            if self.cumulative[index] >= target:
                span = self.cumulative[index] - self.cumulative[index - 1]
                part = 0.0 if span <= 0 else (target - self.cumulative[index - 1]) / span
                first, second = self.points[index - 1], self.points[index]
                return (first[0] + (second[0] - first[0]) * part,
                        first[1] + (second[1] - first[1]) * part)
        return self.points[-1]

    def fraction_at_point(self, point, max_m=DEFAULT_SNAP_M):
        if self.is_empty() or point is None:
            return None
        lat, lon = point
        distances = [GeoMath.meters_between(lat, lon, plat, plon) for plat, plon in self.points]
        index = min(range(len(distances)), key=distances.__getitem__)
        if distances[index] > max_m:
            return None
        return self.cumulative[index] / self.total if self.total else 0.0
