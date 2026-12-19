import unittest
from unittest.mock import MagicMock, patch

from utils.svpd_file import inspect_svpd_file


class SVPDFileTests(unittest.TestCase):
    @patch("utils.svpd_file.pyodbc.connect")
    def test_inspect_file_counts_tables_and_reports_missing_required_tables(self, connect):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.tables.return_value = [MagicMock(table_name="Road"), MagicMock(table_name="Unit")]
        cur.fetchval.side_effect = [1, 0]
        connect.return_value = conn

        counts, warnings = inspect_svpd_file("example.svpd")

        self.assertEqual(counts, {"Road": 1, "Unit": 0})
        self.assertTrue(any("в файле нет таблиц" in warning for warning in warnings))
        self.assertTrue(any("таблица Unit в файле пуста" in warning for warning in warnings))
        conn.close.assert_called_once()

    @patch("utils.svpd_file.pyodbc.connect")
    def test_inspect_file_closes_connection_when_table_listing_fails(self, connect):
        conn = MagicMock()
        conn.cursor.return_value.tables.side_effect = RuntimeError("ошибка чтения")
        connect.return_value = conn

        with self.assertRaisesRegex(RuntimeError, "ошибка чтения"):
            inspect_svpd_file("example.svpd")
        conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
