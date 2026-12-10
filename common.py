import json
import urllib.parse
from pathlib import Path

import pyodbc
from PySide6.QtCore import QFile
from PySide6.QtGui import QIcon
from PySide6.QtUiTools import QUiLoader
from sqlalchemy import create_engine

UI_DIR = Path(__file__).resolve().parent / "ui"
STYLE_DIR = Path(__file__).resolve().parent / "style"
RES_DIR = Path(__file__).resolve().parent / "resources"
DEFAULT_SERVER = r"MSI\SQL2014"
SETTINGS_FILE = Path(__file__).resolve().parent / "settings.json"


def load_style():
    qss = (STYLE_DIR / "app.qss").read_text(encoding="utf-8")
    return (
        qss.replace("@CHECK@", (STYLE_DIR / "check.svg").as_posix())
        .replace("@CHEVRON@", (STYLE_DIR / "chevron.svg").as_posix())
    )


def logo_icon():
    return QIcon(str(RES_DIR / "logo.png"))


def load_ui(name, parent=None):
    loader = QUiLoader()
    file = QFile(str(UI_DIR / name))
    if not file.open(QFile.ReadOnly):
        raise RuntimeError(f"Не удалось открыть {name}")
    widget = loader.load(file, parent)
    file.close()
    if widget is None:
        raise RuntimeError(f"Ошибка загрузки {name}: {loader.errorString()}")
    return widget


def pick_driver():
    drivers = pyodbc.drivers()
    modern = [d for d in drivers if d.startswith("ODBC Driver") and "SQL Server" in d]
    if modern:
        return max(modern, key=lambda d: int("".join(c for c in d.split()[2] if c.isdigit()) or 0))
    if "SQL Server" in drivers:
        return "SQL Server"
    raise RuntimeError(
        "ODBC-драйвер SQL Server не найден. Установите ODBC Driver 17 или 18 for SQL Server."
    )


def make_engine(server, database, login=None, password=None):
    parts = [
        f"DRIVER={{{pick_driver()}}}",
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


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**updates):
    settings = load_settings()
    settings.update(updates)
    SETTINGS_FILE.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
    )