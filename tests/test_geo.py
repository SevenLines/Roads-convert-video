import struct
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

    @staticmethod
    def _image_points_blob(records, tail=b""):
        """Собирает blob Attribute.Image_Points из записей (маркер, X, Y)."""
        result = b"".join(struct.pack("<I5d", marker, x, y, 100.0, 10.0, 0.0)
                          for marker, x, y in records)
        return result + tail

    def test_decode_image_points_reads_forty_four_byte_records(self):
        # Формат из [dbo].[Attribute].Image_Points: 44 байта на запись
        # (маркер + 5 doubles) и завершающий байт в конце blob.
        blob = self._image_points_blob(
            [(418, 10.5, 20.25), (418, -30.0, 40.0)], tail=b"\x00",
        )
        self.assertEqual(GeoMath.decode_image_points(blob),
                         [(10.5, 20.25), (-30.0, 40.0)])

    def test_decode_image_points_filters_garbage_coordinates(self):
        blob = self._image_points_blob([
            (418, 10.0, 20.0),
            (418, 8.0e293, -5.0e293),
            (418, float("nan"), 3.0),
            (418, 1.0e7, 2.0),
        ])
        self.assertEqual(GeoMath.decode_image_points(blob), [(10.0, 20.0)])

    def test_decode_image_points_falls_back_to_pairs_format(self):
        # Запасной формат: счётчик uint32 и пары double по 16 байт.
        blob = struct.pack("<I", 2) + struct.pack("<dddd", 1.5, 2.5, 3.5, 4.5)
        self.assertEqual(GeoMath.decode_image_points(blob),
                         [(1.5, 2.5), (3.5, 4.5)])

    def test_decode_image_points_accepts_memoryview_and_hex(self):
        blob = self._image_points_blob([(418, 7.0, 8.0)])
        self.assertEqual(GeoMath.decode_image_points(memoryview(blob)), [(7.0, 8.0)])
        self.assertEqual(GeoMath.decode_image_points(blob.hex()), [(7.0, 8.0)])
        self.assertEqual(GeoMath.decode_image_points(b"not-a-blob"), [])

    def test_track_align_sample_preserves_endpoints(self):
        points = [(float(i), float(i) * 2) for i in range(100)]
        sampled = TrackAlign.sample(points, 10)
        self.assertLessEqual(len(sampled), 11)
        self.assertEqual(sampled[0], points[0])
        self.assertEqual(sampled[-1], points[-1])
        # Короткая последовательность возвращается без изменений.
        self.assertEqual(TrackAlign.sample(points[:5], 10), points[:5])

    def test_median_dist_handles_dense_track(self):
        track = [(0.0, 55.0 + i * 1e-5, 37.0) for i in range(5000)]
        axis = [(55.0, 37.0), (55.05, 37.0)]
        distance = TrackAlign.median_dist(axis, track)
        self.assertTrue(0.0 <= distance < 500.0)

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
