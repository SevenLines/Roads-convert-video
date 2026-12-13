from sqlalchemy import Column, Integer, String

from models.base import Base


class Params(Base):
    """Параметр атрибута (характеристика объекта съёмки)."""
    __tablename__ = "Params"
    __table_args__ = {"schema": "dbo"}

    ID_Param = Column("ID_Param", Integer, primary_key=True)
    ID_Attribute = Column("ID_Attribute", Integer)
    ID_List = Column("ID_List", Integer)
    ValueParam = Column("ValueParam", String)
    Suffix = Column("Suffix", String)
