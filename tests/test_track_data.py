import unittest
from unittest.mock import Mock, patch

from pages.track_map_data import TrackDataLoader
from repositories.track_repository import SurveyTrackRow


class TrackDataLoaderTests(unittest.TestCase):
    def test_point_validation_rejects_invalid_and_zero_coordinates(self):
        self.assertTrue(TrackDataLoader._valid_point((0, 55.0, 37.0)))
        self.assertFalse(TrackDataLoader._valid_point((0, 0.0, 0.0)))
        self.assertFalse(TrackDataLoader._valid_point((0, 95.0, 37.0)))

    @patch("services.track_service.GeoMath.densify", side_effect=lambda points: [("dense", points)])
    @patch("repositories.track_repository.Session")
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
        with patch("repositories.track_repository.Session") as session_class:
            session_class.return_value.__enter__.return_value.get.return_value = None
            self.assertEqual(TrackDataLoader(object()).road_axis(10), [])

    def test_none_road_id_skips_query(self):
        loader = TrackDataLoader(object())
        loader.repository = Mock()
        loader.repository.road_main_axis.return_value = []
        self.assertEqual(loader.road_axis(None), [])
        loader.repository.road_main_axis.assert_called_once_with(None)

    def test_survey_track_without_row_returns_empty_points(self):
        loader = TrackDataLoader(object())
        loader.repository = Mock()
        loader.repository.survey_track_row.return_value = None
        self.assertEqual(loader.survey_track(7), ([], []))
        loader.repository.survey_track_row.assert_called_once_with(7)

    def test_survey_track_decodes_blob_from_repository(self):
        loader = TrackDataLoader(object())
        loader.repository = Mock()
        loader.repository.survey_track_row.return_value = SurveyTrackRow(b"blob", None, None)
        loader.repository.attribute_image_points.return_value = None
        with patch("services.track_service.Trajectory.decode",
                   return_value=[(0.0, 55.0, 37.0), (0.01, 0.0, 0.0)]) as decode, \
                patch("services.track_service.Trajectory.anchor", return_value=None):
            rows, points = loader.survey_track(7)
        decode.assert_called_once_with(b"blob")
        self.assertEqual(rows, [(0.0, 55.0, 37.0)])
        self.assertEqual(points, [])
        loader.repository.attribute_image_points.assert_not_called()


if __name__ == "__main__":
    unittest.main()
