"""Single owner of keyboard motion, calibration and firmware configuration."""
from collections import deque
import time
from motion import JogPlanner, action, manual_vector, check_target, cap_pitch_rate


class Controller:
    def __init__(self, link, cfg, log=lambda *args: None, clock=time.monotonic):
        self.link, self.cfg, self.log, self.clock = link, cfg, log, clock
        self.queue = deque()
        self.keys = set()
        self.stop(disarm=True)
        self.send('RESET')
        self.apply_config(cfg)

    def send(self, command):
        self.state = self.link.request(command)
        self.log(command, self.state)
        return self.state

    def stop(self, disarm=False):
        self.queue.clear()
        self.keys.clear()
        self.mode = 'idle'
        self.wait_until = self.dwell = 0
        self.jog = JogPlanner()
        return self.send('DISARM' if disarm else 'STOP')

    def apply_config(self, cfg):
        self.stop(disarm=True)
        settings = [*cfg['motor_signs'], *(v for pair in cfg['limits'] for v in pair),
                    cfg['calibration_travel']]
        self.send('CONFIG ' + ' '.join(map(str, settings)))
        self.cfg = cfg

    def zero(self, axis):
        if self.state.busy or self.state.armed or self.state.calibrating:
            raise ValueError('Press Esc before setting zero.')
        return self.send(f'ZERO{axis}')

    def calibration(self):
        if self.state.pitch_zero:
            raise ValueError('Pitch zero is already set for this session.')
        self.stop(disarm=True)
        return self.send('CALARM')

    def arm(self):
        if not self.state.referenced:
            raise ValueError('Set cable zero (Z) and pitch midpoint (P) before arming.')
        self.stop(disarm=True)
        return self.send('ARM')

    def manual(self, keys):
        self.stop()
        if self.state.armed or self.state.calibrating:
            self.keys = set(keys)
            self.mode = 'manual' if self.keys else 'idle'
            if self.keys:
                self.log('JOG_KEYS ' + '+'.join(sorted(self.keys)), self.state)

    def start_action(self, key):
        if not self.state.armed:
            raise ValueError('Press Enter to arm first.')
        self.stop()
        self.queue.extend(action(key, self.cfg))
        self.mode = 'sequence'

    def move(self, target, speed):
        self.send('MOVE ' + ' '.join(map(str, (*target, speed))))

    def tick(self):
        s = self.send('STATE')
        if not (s.armed or s.calibrating):
            self.queue.clear()
            self.keys.clear()
            self.mode = 'idle'
            return
        if s.busy:
            return
        if self.mode == 'manual':
            vector = manual_vector(self.keys, self.cfg['A'])
            if s.calibrating:
                if vector[2]:
                    self.calibration_jog(s.p3, vector[2])
            elif any(vector):
                try:
                    target, speed = self.jog.next(s.position, vector, self.cfg)
                except ValueError as exc:
                    self.stop()
                    raise ValueError(f'Jog reached configured travel. {exc}') from exc
                if target != s.position:
                    self.move(target, speed)
        elif self.mode == 'sequence':
            if self.dwell:
                self.wait_until = self.clock() + self.dwell
                self.dwell = 0
            if self.clock() < self.wait_until:
                return
            if not self.queue:
                self.mode = 'idle'
                return
            target, speed, self.dwell = self.queue.popleft()
            if len(target) == 2:
                target = (*target, s.p3)
            check_target(target, self.cfg)
            self.move(target, cap_pitch_rate(s.position, target, speed, self.cfg['pitch_speed']))

    def calibration_jog(self, position, direction):
        travel = self.cfg['calibration_travel']
        step = direction * self.cfg['calibration_segment_steps']
        proposed = position + step
        if abs(position) <= travel:
            target = max(-travel, min(travel, proposed))
        else:
            target = proposed if abs(proposed) < abs(position) else position
        if target == position:
            self.stop()
            raise ValueError('Setup travel limit reached. Jog in the other direction or review setup travel.')
        self.send(f'CAL {target - position} {self.cfg["calibration_speed"]}')
