import unittest
from unittest.mock import Mock, patch

from pages.track_map_data import TrackDataLoader


class TrackDataLoaderTests(unittest.TestCase):
    def test_point_validation_rejects_invalid_and_zero_coordinates(self):
        self.assertTrue(TrackDataLoader._valid_point((0, 55.0, 37.0)))
        self.assertFalse(TrackDataLoader._valid_point((0, 0.0, 0.0)))
        self.assertFalse(TrackDataLoader._valid_point((0, 95.0, 37.0)))

    @patch("pages.track_map_data.GeoMath.densify", side_effect=lambda points: [("dense", points)])
    @patch("pages.track_map_data.Session")
    def test_road_axis_loads_coordinates_and_densifies(self, session_class, densify):
        session = session_class.return_value.__enter__.return_value
        road = Mock()
        road.get_main_axe_coordinates.return_value = [
            {"lat": 55.0, "lng": 37.0}, {"lat": 55.1, "lng": 37.1},
        ]
        session.get.return_value = road
        result = TrackDataLoader(object()).road_axis(42)
        session.get.assert_called_once()
        densify.assert_called_once_with([(55.0, 37.0), (55.1, 37.1)])
        self.assertEqual(result, [("dense", [(55.0, 37.0), (55.1, 37.1)])])

    def test_missing_road_has_no_axis(self):
        with patch("pages.track_map_data.Session") as session_class:
            session_class.return_value.__enter__.return_value.get.return_value = None
            self.assertEqual(TrackDataLoader(object()).road_axis(10), [])


if __name__ == "__main__":
    unittest.main()
