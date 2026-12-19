import unittest

from pages.track_routes import TrackRouteState
from utils.geo import Route


class TrackRouteStateTests(unittest.TestCase):
    def test_camera_route_is_used_when_camera_mode_and_present(self):
        state = TrackRouteState()
        rows = [(0, 55.0, 37.0), (1, 55.1, 37.1)]
        state.set_camera_rows(rows)
        state.set_attribute_points([(55.0, 37.0), (55.2, 37.2)])
        self.assertEqual(state.route.total, Route.from_rows(rows).total)

    def test_attribute_route_is_fallback_when_camera_missing(self):
        state = TrackRouteState()
        points = [(55.0, 37.0), (55.2, 37.2)]
        state.set_attribute_points(points)
        self.assertEqual(state.route.points, points)
        state.mode = "attr"
        self.assertEqual(state.route.points, points)

    def test_reset_clears_both_routes(self):
        state = TrackRouteState()
        state.set_camera_rows([(0, 55.0, 37.0), (1, 55.1, 37.1)])
        state.set_attribute_points([(55.0, 37.0), (55.2, 37.2)])
        state.reset()
        self.assertTrue(state.camera.is_empty())
        self.assertTrue(state.attribute.is_empty())
        self.assertEqual(state.attr_points, [])
        self.assertEqual(state.mode, "camera")


if __name__ == "__main__":
    unittest.main()
