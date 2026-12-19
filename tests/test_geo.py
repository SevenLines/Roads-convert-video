import unittest
from types import SimpleNamespace

from utils.geo import GeoMath, Route, TrackAlign


class GeoTests(unittest.TestCase):
    def test_format_distance(self):
        self.assertEqual(GeoMath.format_distance(1234), "1 км 234 м")
        self.assertEqual(GeoMath.format_distance(45), "45 м")

    def test_cumulative_distance_and_route_endpoints(self):
        points = [(55.0, 37.0), (55.001, 37.0), (55.002, 37.0)]
        route = Route(points)
        self.assertEqual(len(route.cumulative), len(points))
        self.assertGreater(route.total, 0)
        self.assertEqual(route.point_at_fraction(0), points[0])
        self.assertEqual(route.point_at_fraction(1), points[-1])
        self.assertAlmostEqual(route.fraction_at_point(points[1]), 0.5, delta=0.01)

    def test_uniform_route_and_thinning_preserve_last_point(self):
        points = [(float(i), 0.0) for i in range(20)]
        route = Route(points, uniform=True)
        self.assertEqual(route.total, 19.0)
        thinned = TrackAlign.thin(points, 5)
        self.assertEqual(thinned[-1], points[-1])

    def test_decode_image_points_supports_empty_blob(self):
        self.assertEqual(GeoMath.decode_image_points(None), [])

    def test_track_of_returns_survey_with_decoded_track(self):
        from unittest.mock import patch

        first = SimpleNamespace(Local_Camera_Data=b"first", latitude=None, longitude=None)
        second = SimpleNamespace(Local_Camera_Data=b"second", latitude=1.0, longitude=2.0)
        decoded = [(1.0, 55.0, 37.0)]
        with patch("trajectory.Trajectory.decode", side_effect=[[], decoded]):
            survey, track = TrackAlign.track_of([first, second])
        self.assertIs(survey, second)
        self.assertEqual(track, decoded)



if __name__ == "__main__":
    unittest.main()
