"""Тесты операций подключения к SQL Server."""

import unittest
from unittest.mock import Mock

from services.connection_service import ConnectionService


class ConnectionServiceTests(unittest.TestCase):
    def setUp(self):
        self.engine = Mock()
        self.connection_context = Mock()
        self.connection = Mock()
        self.connection_context.__enter__ = Mock(return_value=self.connection)
        self.connection_context.__exit__ = Mock(return_value=False)
        self.engine.connect.return_value = self.connection_context
        self.factory = Mock(return_value=self.engine)
        self.service = ConnectionService(self.factory)

    def test_databases_excludes_system_databases_and_disposes_engine(self):
        self.connection.execute.return_value = [
            ("master",), ("Roads",), ("msdb",), ("Archive",),
        ]

        names = self.service.databases("server", "login", "password")

        self.assertEqual(names, ["Roads", "Archive"])
        self.factory.assert_called_once_with("server", "master", "login", "password")
        self.engine.dispose.assert_called_once_with()

    def test_databases_disposes_engine_after_query_failure(self):
        self.connection.execute.side_effect = RuntimeError("query failed")

        with self.assertRaisesRegex(RuntimeError, "query failed"):
            self.service.databases("server")

        self.engine.dispose.assert_called_once_with()

    def test_connection_check_disposes_engine_after_success(self):
        self.service.check("server", "Roads", "login", "password")

        self.factory.assert_called_once_with("server", "Roads", "login", "password")
        self.connection.execute.assert_called_once()
        self.engine.dispose.assert_called_once_with()

    def test_connection_check_disposes_engine_after_failure(self):
        self.connection.execute.side_effect = RuntimeError("connection failed")

        with self.assertRaisesRegex(RuntimeError, "connection failed"):
            self.service.check("server", "Roads")

        self.engine.dispose.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
