"""Check local boundaries, battery priority and retained wake state."""
import time
import unittest
from datetime import datetime

from host_helpers import load_schedule


def utc(value):
    return int(datetime.fromisoformat(value + "+00:00").timestamp())


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.env = dict(time=time, INTERVAL=900, RETRY=120)
        load_schedule(self.env)
        self.env["TIMEZONE"] = "US/Eastern"
        self.delay = self.env["choose_delay"]

    def test_night_and_morning(self):
        # December in Eastern time is five hours behind UTC.
        self.assertEqual(self.delay(utc("2026-12-17T03:55")), (300, False))
        self.assertEqual(self.delay(utc("2026-12-17T04:00"), failed=True), (1800, True))
        self.assertEqual(self.delay(utc("2026-12-17T12:55")), (300, True))
        self.assertEqual(self.delay(utc("2026-12-17T13:00")), (900, False))

    def test_low_battery_crosses_boundary(self):
        self.assertEqual(self.delay(utc("2026-12-17T12:55"), low=True), (3600, True))

    def test_daylight_transitions(self):
        until = self.env["seconds_until"]
        # Midnight to 8 AM spans seven hours in spring and nine in autumn.
        self.assertEqual(until(utc("2026-03-08T05:00"), 480), 7 * 3600)
        self.assertEqual(until(utc("2026-11-01T04:00"), 480), 9 * 3600)

    def test_retained_time_and_hint(self):
        now = utc("2026-12-17T04:00")
        self.env["remember_schedule"](now, 1800, True)
        self.assertEqual(self.env["remembered_schedule"](), (now + 1800, True))
        self.assertEqual(self.delay(None, night_hint=True), (1800, True))
        self.env["NIGHT_START"] = self.env["NIGHT_END"]
        self.assertEqual(self.delay(None, night_hint=True), (900, False))
