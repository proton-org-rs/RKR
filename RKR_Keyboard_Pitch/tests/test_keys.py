from types import SimpleNamespace
import unittest

from keyboard_control import Application
from controller import Controller
from motion import load_config
from transport import SimLink
from test_pitch import Clock, CONFIG


class KeyboardTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.cfg = load_config(CONFIG)
        self.link = SimLink(self.clock)
        app = self.app = Application.__new__(Application)
        app.cfg = self.cfg
        app.failed = app.closing = app.stop_latch = False
        app.pressed, app.releases = set(), {}
        app.speed_entries = []
        app.root = SimpleNamespace(focus_set=lambda: None, focus_displayof=lambda: None,
                                   after_cancel=lambda _job: None)
        app.notice = SimpleNamespace(set=lambda _message: None)
        app.control = Controller(self.link, self.cfg, clock=self.clock)

    def press(self, key, widget=None):
        self.app.on_press(SimpleNamespace(keysym=key, widget=widget, state=0))

    def release(self, key):
        self.app.finish_release(key)

    def poll(self, seconds=.035):
        self.clock.now += seconds
        self.app.control.tick()

    def arm(self):
        self.app.control.zero('C')
        self.app.control.zero('P')
        self.press('Return')
        self.release('Return')

    def test_stop_latch_requires_all_held_keys_released(self):
        self.arm()
        self.press('Up')
        self.poll()
        self.poll()
        self.press('space')
        self.release('space')
        self.press('Up')
        self.poll()
        self.assertFalse(self.app.control.state.busy)
        self.assertGreater(self.app.control.state.p3, 0)
        self.release('Up')
        self.press('Up')
        self.poll()
        self.assertTrue(self.app.control.state.busy)
        self.release('Up')
        self.assertFalse(self.app.control.state.busy)

    def test_focus_loss_stops_pitch_setup(self):
        self.press('c')
        self.release('c')
        self.press('Up')
        self.poll()
        self.app.check_focus()
        self.assertFalse(self.app.control.state.calibrating)
        self.assertFalse(self.app.control.state.busy)
        self.assertFalse(self.app.pressed)

    def test_pitch_and_cable_moves_can_be_combined(self):
        self.arm()
        self.press('r')
        self.press('Up')
        for _ in range(7):
            self.poll()
        s = self.app.control.state
        self.assertGreater(s.p1, 0)
        self.assertGreater(s.p3, 0)
        self.assertEqual(s.p2, 0)

    def test_speed_widget_keys_do_not_dispatch_motion(self):
        self.arm()
        widget = object()
        self.app.speed_entries.append(widget)
        self.app.speed_focus(None)
        self.press('Up', widget)
        self.press('r', widget)
        self.poll()
        self.assertFalse(self.app.control.state.armed)
        self.assertEqual(self.app.control.state.position, (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
