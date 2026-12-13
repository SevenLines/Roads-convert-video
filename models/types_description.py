from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import synonym

from models.base import Base


class ListAttrib(Base):
    """Описание типа атрибута (таблица Types_Description)."""
    __tablename__ = "Types_Description"
    __table_args__ = {"schema": "dbo"}

    ID_Type_Attr = Column("ID_Type_Attr", String, primary_key=True)
    ID_Param = Column("ID_Param", Integer, primary_key=True)
    Param_Name = Column("Param_Name", String)
    ID_List = Column("ID_List", Integer)
    IsSuffix = Column("IsSuffix", String)

    # имена, которыми пользуются генераторы отчётов
    id = synonym("ID_Type_Attr")
    name_attribute = synonym("Param_Name")
