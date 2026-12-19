import unittest
from unittest.mock import Mock

from generators.excel_report_data import ExcelReportDataCollector


class ExcelReportDataCollectorTests(unittest.TestCase):
    @staticmethod
    def database_with_session(session):
        database = Mock()
        database.session.return_value = Mock(__enter__=Mock(return_value=session), __exit__=Mock(return_value=False))
        return database

    def test_collect_returns_road_details_and_raw_report_data(self):
        road = Mock(Name="Test Road", id=12)
        road.get_length.return_value = (0, 1500)
        high = Mock(id=44)
        session = Mock()
        session.query.return_value.filter.return_value.first.return_value = road
        session.query.return_value.join.return_value.filter.return_value.first.return_value = high
        database = self.database_with_session(session)
        generator = Mock()
        generator._get_raw_data.return_value = ["row"]
        report_class = Mock()
        report_class.table_generator_class.return_value = generator

        result = ExcelReportDataCollector(lambda: database).collect(12, [(report_class, "Profile")])

        self.assertEqual(result, ("Test Road", 1500, [(report_class, "Profile", ["row"])]))
        report_class.table_generator_class.assert_called_once_with(44, road, database, m_to=1500)

    def test_collect_raises_for_missing_road(self):
        session = Mock()
        session.query.return_value.filter.return_value.first.return_value = None
        database = self.database_with_session(session)
        with self.assertRaisesRegex(ValueError, "Дорога с ID 99 не найдена"):
            ExcelReportDataCollector(lambda: database).collect(99, [])


if __name__ == "__main__":
    unittest.main()
