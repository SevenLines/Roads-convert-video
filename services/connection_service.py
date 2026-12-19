"""Операции подключения к SQL Server без привязки к интерфейсу."""

from sqlalchemy import text

from common import Db


class ConnectionService:
    """Получает доступные базы и проверяет параметры подключения."""

    SYSTEM_DATABASES = frozenset({
        "master", "model", "tempdb", "msdb",
        "ReportServer", "ReportServerTempDB", "distribution",
    })

    def __init__(self, engine_factory=None):
        self.engine_factory = engine_factory or (
            lambda server, database, login, password: Db.make_engine(
                server, database, login, password
            )
        )

    def databases(self, server, login=None, password=None):
        """Возвращает доступные пользовательские базы указанного сервера."""
        engine = self.engine_factory(
            server,
            "master",
            login,
            password,
        )
        try:
            with engine.connect() as conn:
                return [
                    row[0]
                    for row in conn.execute(text(
                        "SELECT name FROM sys.databases "
                        "WHERE state = 0 ORDER BY name"
                    ))
                    if row[0] not in self.SYSTEM_DATABASES
                ]
        finally:
            engine.dispose()

    def check(self, server, database, login=None, password=None):
        """Открывает соединение и выполняет короткую проверку."""
        engine = self.engine_factory(server, database, login, password)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        finally:
            engine.dispose()
