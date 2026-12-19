import unittest

from utils.video_timeline import VideoTimeline


class VideoTimelineTests(unittest.TestCase):
    def test_frame_count_and_number(self):
        timeline = VideoTimeline(duration=10.0, fps=25.0)
        self.assertEqual(timeline.frame_count(), 250)
        self.assertEqual(timeline.frame_number(0.0), 1)
        self.assertEqual(timeline.frame_number(1.0), 26)

    def test_fraction_round_trip_uses_frame_position(self):
        timeline = VideoTimeline(duration=10.0, fps=25.0)
        for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
            seek = timeline.time_at_fraction(fraction)
            self.assertAlmostEqual(timeline.position_fraction(seek), fraction, delta=1 / 249)

    def test_track_time_maps_video_endpoints_to_track_span(self):
        timeline = VideoTimeline(duration=10.0, fps=25.0)
        timeline.set_track_span(20.0, 80.0)
        self.assertEqual(timeline.track_span(), 60.0)
        self.assertAlmostEqual(timeline.track_time(timeline.time_at_fraction(0)), 20.0)
        self.assertAlmostEqual(timeline.track_time(timeline.time_at_fraction(1)), 80.0)
        self.assertIn("трек", timeline.track_time_label(2.0))

    def test_invalid_track_span_is_cleared(self):
        timeline = VideoTimeline()
        timeline.set_track_span(12, 4)
        self.assertEqual(timeline.track_span(), 0.0)
        self.assertEqual(timeline.track_time_label(1.0), "")

    def test_end_limit_reserves_frame_margin(self):
        timeline = VideoTimeline(duration=10.0, fps=25.0)
        self.assertAlmostEqual(timeline.end_limit(), 10.0 - 1.5 / 25.0)


if __name__ == "__main__":
    unittest.main()
