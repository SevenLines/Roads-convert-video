import math


def get_offset(lat, lng, offset_lat, offset_lng):
    """Переводит смещение в метрах в градусы широты/долготы."""
    new_lat = lat + offset_lat * 0.0000089
    new_long = lng + (offset_lng * 0.0000089) / math.cos(lat * 0.018)
    return new_lat, new_long


class SVPDPoint:
    """Точка из поля Attribute.Image_Points (44 байта на точку)."""

    FORMAT = "=iddddd"
    SIZE = 44

    def __init__(self, type, x, y, z, l, a):
        self.type = type
        # точные значения нужны для азимутов на коротких участках:
        # округление до 2 м² на отрезке в 10 м сдвигает минуты угла
        self.raw_x = x
        self.raw_y = y
        self.x = round(x, 2)
        self.y = round(y, 2)
        self.z = round(z, 2)
        self.l = round(l, 2)
        self.a = round(a, 2)

    def __str__(self):
        return "x={},y={},z={},l={},a={}".format(
            self.x, self.y, self.z, self.l, self.a
        )

    def __repr__(self):
        return "<Point({})>".format(self)

    @staticmethod
    def distance(point1, point2):
        return math.sqrt(
            (point2.x - point1.x) ** 2
            + (point2.y - point1.y) ** 2
            + (point2.z - point1.z) ** 2
        )

    def get_lat_lng(self, lat, lng):
        return get_offset(lat, lng, self.x, self.y)
