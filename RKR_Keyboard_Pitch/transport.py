"""RKR protocol 2 and a timing/position simulator."""
from dataclasses import dataclass, replace
import os
import time


@dataclass
class State:
    p1: int = 0
    p2: int = 0
    p3: int = 0
    busy: bool = False
    armed: bool = False
    cable_zero: bool = False
    pitch_zero: bool = False
    calibrating: bool = False

    @property
    def position(self):
        return self.p1, self.p2, self.p3

    @property
    def referenced(self):
        return self.cable_zero and self.pitch_zero


class CommandRejected(RuntimeError):
    """Firmware received the line and rejected the command."""


def parse_state(line):
    if line.startswith('ERR '):
        raise CommandRejected(line[4:])
    parts = line.split()
    if len(parts) != 9 or parts[0] != 'STATE':
        raise RuntimeError(f'Unexpected firmware response: {line}')
    try:
        values = list(map(int, parts[1:]))
    except ValueError as exc:
        raise RuntimeError(f'Malformed firmware state: {line}') from exc
    if any(v not in (0, 1) for v in values[3:]):
        raise RuntimeError('Invalid firmware flags')
    return State(*values[:3], *(bool(v) for v in values[3:]))


class SerialLink:
    def __init__(self, port):
        import serial
        self.serial = serial.Serial(port, 115200, timeout=0.02, write_timeout=0.15,
                                    exclusive=True if os.name == 'posix' else None)
        try:
            time.sleep(2)
            self.serial.reset_input_buffer()
            if self.exchange('HELLO') != 'RKR 2':
                raise RuntimeError('Flash the included pitch firmware (RKR protocol 2).')
        except Exception:
            self.serial.close()
            raise

    def exchange(self, command):
        self.serial.write((command + '\n').encode('ascii'))
        deadline = time.monotonic() + 0.25
        data = bytearray()
        while time.monotonic() < deadline:
            data.extend(self.serial.read_until(b'\n', 121 - len(data)))
            if len(data) > 120:
                raise RuntimeError('Oversized serial response')
            if data.endswith(b'\n'):
                return data.decode('ascii').strip()
        raise TimeoutError('No controller acknowledgement. Check USB and firmware.')

    def request(self, command):
        return parse_state(self.exchange(command))

    def close(self):
        self.serial.close()


class SimLink:
    """Simulates emitted pulses and protocol interlocks without a serial device."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.s = State()
        self.signs = (1, 1, 1)
        self.limits = None
        self.travel = 0
        self.last = self.start = clock()
        self.origin = self.target = (0, 0, 0)
        self.rate = 100

    def advance(self):
        now = self.clock()
        s = self.s
        enabled = s.armed or s.calibrating
        if s.busy:
            end = min(now, self.last + 0.5) if enabled else now
            delta = [t - p for p, t in zip(self.origin, self.target)]
            total = max(map(abs, delta))
            ticks = min(total, int(max(0, end - self.start) * self.rate))
            s.p1, s.p2, s.p3 = [p + (1 if d >= 0 else -1) * (ticks * abs(d) // total)
                                for p, d in zip(self.origin, delta)]
            s.busy = ticks < total
        if enabled and now - self.last > 0.5:
            s.busy = s.armed = s.calibrating = False

    def configure(self, args):
        s = self.s
        signs = tuple(args[:3])
        limits = tuple(zip(args[3:9:2], args[4:9:2]))
        if (any(sign not in (-1, 1) for sign in signs)
                or any(not (-20000 <= lo < 0 < hi <= 20000) for lo, hi in limits)
                or not 1 <= args[9] <= 2000):
            raise CommandRejected('config')
        position = [p * old * new for p, old, new in zip(s.position, self.signs, signs)]
        if any(known and not lo <= p <= hi for known, p, (lo, hi) in
               zip((s.cable_zero, s.cable_zero, s.pitch_zero), position, limits)):
            raise CommandRejected('position_outside_new_limits')
        s.p1, s.p2, s.p3 = position
        self.signs, self.limits, self.travel = signs, limits, args[9]

    def start_move(self, target, speed):
        self.origin, self.target = self.s.position, target
        self.rate = speed
        self.last = self.start = self.clock()
        self.s.busy = self.origin != target

    def request(self, command):
        self.advance()
        op, *parts = command.split()
        args = [int(p) for p in parts]
        s = self.s
        idle = not (s.busy or s.armed or s.calibrating)
        if op == 'STOP' and not args:
            s.busy = False
            self.last = self.clock()
        elif op == 'DISARM' and not args:
            s.busy = s.armed = s.calibrating = False
        elif op == 'STATE' and not args:
            self.last = self.clock()
        elif op == 'RESET' and not args and idle:
            s.p1 = s.p2 = s.p3 = 0
            s.cable_zero = s.pitch_zero = False
        elif op == 'CONFIG' and len(args) == 10 and idle:
            self.configure(args)
        elif op in ('ZEROC', 'ZEROP') and self.limits and not args and idle:
            if op == 'ZEROC':
                s.p1 = s.p2 = 0
                s.cable_zero = True
            else:
                s.p3 = 0
                s.pitch_zero = True
        elif op == 'CALARM' and self.limits and not args and idle and not s.pitch_zero:
            s.calibrating = True
            self.last = self.clock()
        elif op == 'ARM' and self.limits and not args and idle and s.referenced:
            s.armed = True
            self.last = self.clock()
        elif op == 'CAL' and len(args) == 2 and s.calibrating and not s.busy:
            step, speed = args
            target = s.p3 + step
            if (not 1 <= abs(step) <= 20 or not 1 <= speed <= 100
                    or (abs(target) > self.travel and abs(target) >= abs(s.p3))):
                raise CommandRejected('range')
            self.start_move((s.p1, s.p2, target), speed)
        elif op == 'MOVE' and len(args) == 4 and s.armed and not s.busy:
            if not 1 <= args[3] <= 1000 or any(
                    not lo <= p <= hi for p, (lo, hi) in zip(args[:3], self.limits)):
                raise CommandRejected('range')
            self.start_move(tuple(args[:3]), args[3])
        else:
            raise CommandRejected('command_or_state')
        return replace(s)

    def close(self):
        pass
