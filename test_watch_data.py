import json
import unittest
import time
from datetime import datetime, timedelta
from watch_data import aggregate, read_hr, Metrics

NOW = int(datetime(2020, 2, 3, 20).timestamp())


def row(at=NOW, sid="101", revision=0, **payload):
    return dict(time=at, sid=sid, value=json.dumps(payload), update_time=revision)


class WatchDataTests(unittest.TestCase):
    def test_phone_never_replaces_missing_watch(self):
        m = aggregate({"steps": [row(sid="hlth.gen_1", steps=182)],
                       "heart_rate": [row(NOW - 3*86400, bpm=67)]}, NOW)
        self.assertTrue(m.phone_only)
        self.assertIsNone(m.steps)
        self.assertIsNone(m.bpm)
        self.assertIsNone(m.kcal)

    def test_phone_and_revisions(self):
        m = aggregate({"steps": [row(steps=31, revision=2), row(steps=20, revision=1),
                                 row(NOW - 60, steps=53), row(sid="hlth.gen_", steps=90)],
                       "calories": [row(calories=0)]}, NOW)
        self.assertEqual((m.steps, m.kcal), (84, 0))

    def test_no_walking_calorie_estimate(self):
        m = aggregate({"steps": [row(steps=0, calories=5)]}, NOW)
        self.assertEqual(m.steps, 0)
        self.assertIsNone(m.kcal)

    def test_multiple_devices(self):
        m = aggregate({"steps": [row(steps=20), row(sid="202", steps=3)]}, NOW)
        self.assertTrue(m.ambiguous)
        self.assertIsNone(m.steps)

    def test_hr_manual_later(self):
        m = aggregate({"heart_rate": [row(NOW-60, bpm=50), row(bpm=0), row(NOW+1, bpm=89)],
                       "single_heart_rate": [row(bpm=60)]}, NOW)
        self.assertEqual(m.bpm, 60)

    def test_primary_plus_nap_no_double_subtract(self):
        end = NOW - 11*3600
        nap = NOW - 6*3600
        main = row(end, bedtime=end-500*60, duration=440, sleep_awake_duration=60)
        short = row(nap, bedtime=nap-25*60, duration=25)
        phone = row(end, sid="hlth.gen_x", bedtime=end-600*60, duration=600)
        partial = row(bedtime=NOW-40*60, duration=40, is_uncomplete=True)
        m = aggregate({"sleep": [main, short, phone, short, partial]}, NOW)
        self.assertEqual(m.minutes, 465)

    def test_overlap_sleep(self):
        m = aggregate({"sleep": [row(NOW-600, bedtime=NOW-3600, duration=50),
                                 row(bedtime=NOW-2400, duration=40)]}, NOW)
        self.assertEqual(m.minutes, 60)

    def test_stages_with_awake(self):
        end = NOW
        items = [{"state": s, "start_time": end-a, "end_time": end-b}
                 for s, a, b in [(2,3600,2400), (5,2400,1800), (4,1800,0)]]
        m = aggregate({"sleep": [row(bedtime=end-3600, duration=50, items=items),
                                 row(end-1800, bedtime=end-2400, duration=10)]}, NOW)
        self.assertEqual(m.minutes, 60)

    def test_ble(self):
        self.assertEqual(read_hr(bytes([0, 95])), 95)
        self.assertEqual(read_hr(bytes([7, 4, 1])), 260)
        for invalid in (b"", bytes([1, 80]), bytes([4, 80]), bytes([0, 0])):
            self.assertIsNone(read_hr(invalid))

    def test_rollover(self):
        m = aggregate({"steps": [row(steps=100)], "calories": [row(calories=100)]},
                      NOW+86400)
        self.assertIsNone(m.steps)
        self.assertIsNone(m.kcal)


class DisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import widget
        cls.app = widget.QApplication.instance() or widget.QApplication([])
        cls.b = widget.Bubble()

    def test_live_priority_offline_and_expiry(self):
        b = self.b
        today = datetime.now().date()
        b.on_heart(73, time.perf_counter())
        b.set_values(Metrics(today, bpm=64, hr_at=int(time.time())), time.perf_counter())
        b.on_status("断网")
        self.assertEqual(b._bpm, 73)
        self.assertTrue(b.direct and b.offline)
        b.last_pulse -= 10
        b.update_display()
        self.assertFalse(b.direct)
        self.assertEqual(b._bpm, 64)
        b.set_values(Metrics(today, bpm=64, hr_at=int(time.time())-905), time.perf_counter())
        self.assertIsNone(b._bpm)
        b.set_values(Metrics(today-timedelta(days=1), steps=123, minutes=90), time.perf_counter())
        self.assertIsNone(b._steps)
        self.assertIsNone(b._sleep)


if __name__ == '__main__':
    unittest.main()
