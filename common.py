"""Общие службы приложения.

Три темы собраны в три класса:

* :class:`Ui` — пути к ресурсам, стиль, загрузка ``.ui`` файлов;
* :class:`Db` — ODBC-драйвер и движок SQLAlchemy;
* :class:`Settings` — пользовательские настройки в ``settings.json``.
"""

import json
import urllib.parse
from pathlib import Path

import pyodbc
from PySide6.QtCore import QFile
from PySide6.QtGui import QIcon
from PySide6.QtUiTools import QUiLoader
from sqlalchemy import create_engine

import resources_rc  # noqa: F401 — регистрирует ресурсы иконок (resources/icons.qrc)
from pages.frame_label import FrameLabel
from pages.roads_table import RoadsTable

BASE_DIR = Path(__file__).resolve().parent


class Ui:
    """Ресурсы интерфейса: каталоги, стиль, логотип, загрузчик форм."""

    UI_DIR = BASE_DIR / "ui"
    STYLE_DIR = BASE_DIR / "style"
    RES_DIR = BASE_DIR / "resources"

    #: promoted-виджеты, которые нужно зарегистрировать в QUiLoader
    CUSTOM_WIDGETS = {"FrameLabel": FrameLabel, "RoadsTable": RoadsTable}

    @classmethod
    def style(cls):
        """Таблица стилей приложения с подставленными путями к картинкам."""
        qss = (cls.STYLE_DIR / "app.qss").read_text(encoding="utf-8")
        return (
            qss.replace("@CHECK@", (cls.STYLE_DIR / "check.svg").as_posix())
            .replace("@CHEVRON@", (cls.STYLE_DIR / "chevron.svg").as_posix())
        )

    @classmethod
    def logo_icon(cls):
        return QIcon(str(cls.RES_DIR / "logo.png"))

    @classmethod
    def load(cls, name, parent=None):
        """Загрузить форму ``ui/<name>``."""
        loader = QUiLoader()
        for widget_class in cls.CUSTOM_WIDGETS.values():
            loader.registerCustomWidget(widget_class)
        file = QFile(str(cls.UI_DIR / name))
        if not file.open(QFile.ReadOnly):
            raise RuntimeError(f"Не удалось открыть {name}")
        widget = loader.load(file, parent)
        file.close()
        if widget is None:
            raise RuntimeError(f"Ошибка загрузки {name}: {loader.errorString()}")
        return widget


class Db:
    """Подключение к SQL Server через ODBC."""

    DEFAULT_SERVER = r"MSI\SQL2014"

    @staticmethod
    def driver():
        """Выбрать самый новый ODBC-драйвер SQL Server."""
        drivers = pyodbc.drivers()
        modern = [d for d in drivers if d.startswith("ODBC Driver") and "SQL Server" in d]
        if modern:
            return max(
                modern,
                key=lambda d: int("".join(c for c in d.split()[2] if c.isdigit()) or 0),
            )
        if "SQL Server" in drivers:
            return "SQL Server"
        raise RuntimeError(
            "ODBC-драйвер SQL Server не найден. "
            "Установите ODBC Driver 17 или 18 for SQL Server."
        )

    @classmethod
    def make_engine(cls, server, database, login=None, password=None):
        """Движок SQLAlchemy для указанной базы."""
        parts = [
            f"DRIVER={{{cls.driver()}}}",
            f"SERVER={server}",
            f"DATABASE={database}",
            "TrustServerCertificate=yes",
        ]
        if login:
            parts += [f"UID={login}", f"PWD={password}"]
        else:
            parts.append("Trusted_Connection=yes")
        url = "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(";".join(parts))
        return create_engine(url)


class Settings:
    """Настройки пользователя (сервер, база, логин) в ``settings.json``."""

    FILE = BASE_DIR / "settings.json"

    @classmethod
    def load(cls):
        try:
            return json.loads(cls.FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @classmethod
    def save(cls, **updates):
        settings = cls.load()
        settings.update(updates)
        cls.FILE.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
        )
