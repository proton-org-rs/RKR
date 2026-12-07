import csv
import tempfile
import unittest
from pathlib import Path

from controller import Controller
from keyboard_control import Recorder
from motion import load_config, validate_config, JogPlanner, manual_vector
from transport import CommandRejected, SimLink, parse_state

CONFIG = Path(__file__).resolve().parents[1] / 'config.json'


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class PitchTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(CONFIG)
        self.clock = Clock()
        self.link = SimLink(self.clock)
        self.logs = []
        self.control = Controller(self.link, self.cfg, lambda cmd, s: self.logs.append((cmd, s)),
                                  self.clock)

    def tick(self, repeat=1):
        for _ in range(repeat):
            self.clock.now += 0.03
            self.control.tick()

    def arm(self):
        self.control.zero('C')
        self.control.zero('P')
        self.control.arm()

    def test_setup_interlocks_and_separate_zeros(self):
        self.control.zero('C')
        with self.assertRaises(ValueError):
            self.control.arm()
        self.control.calibration()
        with self.assertRaises(CommandRejected):
            self.link.request('MOVE 1 0 1 50')
        self.control.manual({'Up', 'r'})
        self.tick(9)
        self.control.stop(disarm=True)
        self.assertEqual(self.control.state.position[:2], (0, 0))
        self.assertGreater(self.control.state.p3, 0)
        self.assertTrue(self.control.state.cable_zero)
        self.control.zero('P')
        self.assertEqual(self.control.state.position, (0, 0, 0))
        self.assertTrue(self.control.arm().armed)

    def test_setup_watchdog_stops_and_disables_calibration(self):
        self.control.calibration()
        self.link.request('CAL 20 20')
        self.clock.now += 1
        s = self.link.request('STATE')
        self.assertEqual(s.position, (0, 0, 10))
        self.assertFalse(s.busy or s.calibrating)
        with self.assertRaises(CommandRejected):
            self.link.request('CAL 1 20')

    def test_setup_limits_and_reverse(self):
        self.cfg['calibration_travel'] = 7
        self.control.apply_config(self.cfg)
        self.control.calibration()
        self.control.manual({'Up'})
        with self.assertRaisesRegex(ValueError, 'Setup travel'):
            self.tick(20)
        self.assertEqual(self.control.state.p3, 7)
        self.control.manual({'Down'})
        self.tick(8)
        self.assertLess(self.control.state.p3, 7)

    def test_setup_limit_change_does_not_jump_by_more_than_segment(self):
        self.control.calibration()
        self.control.manual({'Up'})
        self.tick(40)
        self.control.apply_config({**self.cfg, 'calibration_travel': 1})
        self.control.calibration()
        start = self.control.state.p3
        self.assertGreater(start, 5)
        self.control.manual({'Down'})
        self.tick()
        self.assertEqual(self.logs[-1][0], 'CAL -5 40')

    def test_zero_requires_disarm(self):
        self.control.calibration()
        with self.assertRaises(ValueError):
            self.control.zero('P')
        self.control.stop(disarm=True)
        self.arm()
        with self.assertRaises(CommandRejected):
            self.link.request('ZEROP')

    def test_return_and_planar_curl(self):
        self.arm()
        self.control.move((0, 0, 20), 60)
        self.tick(15)
        self.control.start_action('j')
        self.tick(85)
        self.assertEqual(self.control.state.position, (*self.cfg['curl_left_target'], 20))
        self.control.start_action('h')
        self.tick(85)
        self.assertEqual(self.control.state.position, (0, 0, 0))

    def test_mixed_presets_keep_then_change_pitch(self):
        self.cfg['presets']['1'] = {'name': 'Mixed', 'repeat': 1, 'dwell_ms': 60,
                                    'speed': 300, 'waypoints': [[5, 0, 15], [0, -5], [0, 0, 0]]}
        self.arm()
        self.control.start_action('1')
        self.tick(40)
        moves = [cmd for cmd, _ in self.logs if cmd.startswith('MOVE')]
        self.assertEqual(moves, ['MOVE 5 0 15 60', 'MOVE 0 -5 15 300', 'MOVE 0 0 0 60'])

    def test_live_update_is_atomic_and_preserves_references(self):
        self.arm()
        self.control.move((0, 0, 20), 60)
        self.tick(15)
        limits = [*self.cfg['limits'][:2], [-10, 10]]
        with self.assertRaisesRegex(CommandRejected, 'position_outside'):
            self.control.apply_config({**self.cfg, 'limits': limits})
        self.assertIs(self.cfg, self.control.cfg)
        self.assertFalse(self.control.state.armed)
        next_cfg = {**self.cfg, 'pitch_speed': 35, 'motor_signs': [1, 1, -1]}
        self.control.apply_config(next_cfg)
        self.assertEqual(self.control.state.p3, -20)
        self.assertTrue(self.control.state.referenced)
        self.assertTrue(self.control.arm().armed)

    def test_reconnect_invalidates_both_references(self):
        self.arm()
        replacement = Controller(self.link, self.cfg, clock=self.clock)
        self.assertFalse(replacement.state.cable_zero)
        self.assertFalse(replacement.state.pitch_zero)

    def test_manual_vectors_and_pitch_limit(self):
        self.assertEqual(manual_vector({'Left', 'm', 'Up'}, .25), (1, -.25, 1))
        self.assertEqual(manual_vector({'Up', 'Down', 'r'}, 1), (1, 0, 0))
        p, speed = JogPlanner().next((0, 0, 98), (0, 0, 1), self.cfg)
        self.assertEqual((p, speed), ((0, 0, 100), 60))
        with self.assertRaises(ValueError):
            JogPlanner().next(p, (0, 0, 1), self.cfg)

    def test_mixed_jog_respects_pitch_pulse_rate(self):
        planner = JogPlanner()
        position = (0, 0, 0)
        for _ in range(8):
            target, speed = planner.next(position, (1, -0.25, 1), self.cfg)
            delta = [abs(a - b) for a, b in zip(position, target)]
            self.assertGreater(delta[0], 0)
            self.assertGreater(delta[2], 0)
            self.assertLessEqual(speed * delta[2], self.cfg['pitch_speed'] * max(delta))
            position = target

    def test_legacy_profile_and_invalid_profile(self):
        raw = {**self.cfg, 'motor_signs': [1, 1], 'limits': self.cfg['limits'][:2],
               'steps_per_revolution': [800, 800]}
        raw.pop('calibration_speed')
        migrated = validate_config(raw)
        self.assertEqual(migrated['motor_signs'], [1, 1, 1])
        self.assertEqual(migrated['calibration_speed'], 40)
        with self.assertRaisesRegex(ValueError, 'calibration_speed'):
            validate_config({**raw, 'calibration_speed': 101})

    def test_protocol_parser_distinguishes_fault_from_setting_error(self):
        status = parse_state('STATE 20 3 -2 0 0 1 1 0')
        self.assertEqual(status.position, (20, 3, -2))
        self.assertTrue(status.referenced)
        with self.assertRaises(RuntimeError):
            parse_state('STATE 20 z -2 0 0 1 1 0')
        with self.assertRaises(CommandRejected):
            parse_state('ERR range')

    def test_recording_opt_in_sampling_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            location = Path(directory) / 'logs'
            recorder = Recorder(location, True)
            state = parse_state('STATE 1 2 3 0 0 1 1 0')
            recorder.record('STATE', state)
            self.assertFalse(location.exists())
            first = recorder.start(self.cfg)
            recorder.settings(self.cfg, state)
            recorder.record('STATE', state)
            recorder.record('STATE', state)
            recorder.record('ZEROP', state)
            recorder.stop()
            recorder.record('STATE', state)
            second = recorder.start(self.cfg)
            recorder.stop()
            self.assertNotEqual(first, second)
            with first.open(newline='') as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([r['event'] for r in rows], ['SETTINGS', 'STATE', 'ZEROP'])
            self.assertEqual(rows[1]['pitch_pulses'], '3')


if __name__ == '__main__':
    unittest.main()
