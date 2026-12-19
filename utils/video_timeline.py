"""Pure video/track timeline calculations (no Qt dependencies)."""

FRAME_INSET = 0.4


class VideoTimeline:
    """Frame and timeline calculations for a video synchronized to a track."""

    FIRST_SEEK = 0.001
    DEFAULT_DURATION = 3600.0
    DEFAULT_FPS = 25.0

    def __init__(self, duration=0.0, fps=DEFAULT_FPS):
        self.duration = duration
        self.fps = fps
        self.track_start = 0.0
        self.track_end = 0.0

    def current_frame_duration(self):
        return 1.0 / self.fps if self.fps and self.fps > 0 else 1.0 / self.DEFAULT_FPS

    def frame_number(self, t):
        return max(1, int(round(t * self.fps)) + 1)

    def frame_count(self):
        if self.duration <= 0:
            return 0
        return max(1, int(round(self.duration * self.fps)))

    def frame_label(self, t):
        total = self.frame_count()
        number = self.frame_number(t)
        if total:
            return f"кадр {number}/{total} · {t:.2f} с"
        return f"кадр {number} · {t:.2f} с"

    def set_track_span(self, start_time, end_time):
        try:
            start = max(0.0, float(start_time or 0.0))
            end = max(0.0, float(end_time or 0.0))
        except (TypeError, ValueError):
            start = end = 0.0
        if end <= start:
            start = end = 0.0
        self.track_start = start
        self.track_end = end

    def track_span(self):
        return max(0.0, self.track_end - self.track_start)

    def position_fraction(self, video_time):
        total = self.frame_count()
        if total > 1:
            index = min(total - 1, max(0, self.frame_number(video_time) - 1))
            return index / (total - 1)
        if self.duration > 0:
            return max(0.0, min(1.0, float(video_time or 0.0) / self.duration))
        return 0.0

    def time_at_fraction(self, fraction):
        try:
            frac = max(0.0, min(1.0, float(fraction or 0.0)))
        except (TypeError, ValueError):
            frac = 0.0
        total = self.frame_count()
        if total > 1:
            index = int(round(frac * (total - 1)))
            index = min(total - 1, max(0, index))
            return (index + FRAME_INSET) * self.current_frame_duration()
        if self.duration > 0:
            return max(self.FIRST_SEEK, frac * self.duration)
        return self.FIRST_SEEK

    def track_time(self, video_time):
        span = self.track_span()
        if span <= 0:
            return max(0.0, float(video_time or 0.0))
        return self.track_start + self.position_fraction(video_time) * span

    def track_time_label(self, video_time):
        if self.track_span() <= 0:
            return ""
        return f"трек {self.track_time(video_time):.2f} с"

    def end_limit(self):
        if self.duration > 0:
            return max(self.FIRST_SEEK, self.duration - 1.5 * self.current_frame_duration())
        if self.track_end > 0:
            return self.track_end
        return None
