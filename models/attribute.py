import struct

from sqlalchemy import Column, Integer, LargeBinary, String, ForeignKey
from sqlalchemy.orm import relationship, synonym

from models.base import Base
from models.svpd_point import SVPDPoint


class Attribute(Base):
    """Атрибут съёмки (траектории, дефекты и т.д.)."""
    __tablename__ = "Attribute"
    __table_args__ = {"schema": "dbo"}

    ID_Attribute = Column("ID_Attribute", Integer, primary_key=True)
    ID_High = Column("ID_High", Integer, ForeignKey("dbo.High.ID_High"))
    ID_Operator = Column("ID_Operator", Integer)
    ID_Type_Attr = Column("ID_Type_Attr", String)
    L1 = Column("L1", Integer)
    L2 = Column("L2", Integer)
    Image_Points = Column("Image_Points", LargeBinary)
    Image_Counts = Column("Image_Counts", LargeBinary)

    # имена, которыми пользуются генераторы отчётов
    id = synonym("ID_Attribute")
    high_id = synonym("ID_High")

    # связи
    high = relationship("High", back_populates="attributes", viewonly=True)

    @classmethod
    def get_points(cls, image_points, image_counts):
        """Разбирает бинарное поле Image_Points в список SVPDPoint."""
        count = struct.unpack("i", image_counts[:4])[0]
        points = []
        for i in range(count):
            data = struct.unpack(
                SVPDPoint.FORMAT,
                image_points[i * SVPDPoint.SIZE:(i + 1) * SVPDPoint.SIZE],
            )
            points.append(SVPDPoint(*data))
        return points

    @classmethod
    def query_by_road(cls, session, road_id):
        from models.high import High
        from models.way import Way

        return (
            session.query(Attribute)
            .join(High, High.ID_High == Attribute.ID_High)
            .join(Way, Way.ID_Way == High.ID_Way)
            .filter(Way.ID_Road == road_id)
        )

    @classmethod
    def query_by_high(cls, session, high_id):
        return session.query(Attribute).filter(Attribute.ID_High == high_id)

    @property
    def points_count(self):
        return struct.unpack("i", self.Image_Counts[:4])[0]

    @property
    def points(self):
        return self.get_points(self.Image_Points, self.Image_Counts)

    def points_geo(self, lat, lng):
        for point in self.points:
            yield point.get_lat_lng(lat, lng)
