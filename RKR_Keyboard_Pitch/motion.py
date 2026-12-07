"""Configuration and three-axis motion planning."""
from copy import deepcopy
import json
import math
from pathlib import Path

MAX_RATE = 1000
HARD_LIMIT = 20000
SPEED_FIELDS = {
    'jog_speed': 'Cable jog',
    'pitch_speed': 'Pitch',
    'curl_speed': 'Curl / return',
    'preset_speed': 'Preset',
    'calibration_speed': 'Setup jog',
}
PITCH_DEFAULTS = {
    'pitch_speed': 60, 'pitch_segment_steps': 8, 'calibration_speed': 40,
    'calibration_segment_steps': 5, 'calibration_travel': 200, 'log_hz': 2,
}


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name}: expected integer in [{low}, {high}]')


def check_target(target, cfg, allow_planar=False):
    lengths = (2, 3) if allow_planar else (3,)
    if not isinstance(target, (list, tuple)) or len(target) not in lengths:
        raise ValueError(f'Target must contain {"two or three" if allow_planar else "three"} pulse counts')
    for i, value in enumerate(target):
        integer(value, f'{("M1", "M2", "Pitch")[i]} target', *cfg['limits'][i])
    return tuple(target)


def validate_config(raw):
    if not isinstance(raw, dict):
        raise ValueError('Settings must be a JSON object')
    c = deepcopy(raw)
    for key, value in PITCH_DEFAULTS.items():
        c.setdefault(key, value)
    try:
        return _validate(c)
    except KeyError as exc:
        raise ValueError(f'Missing setting: {exc.args[0]}') from exc
    except TypeError as exc:
        raise ValueError(f'Invalid settings structure: {exc}') from exc


def _validate(c):
    for key, default in [('motor_signs', 1), ('steps_per_revolution', 800), ('limits', [-100, 100])]:
        values = c[key]
        if not isinstance(values, list) or len(values) not in (2, 3):
            raise ValueError(f'{key} requires two legacy entries or three entries')
        if len(values) == 2:
            values.append(default)
    for sign in c['motor_signs']:
        if type(sign) is not int or sign not in (-1, 1):
            raise ValueError('Each motor sign must be +1 or -1')
    for value in c['steps_per_revolution']:
        integer(value, 'steps_per_revolution', 1, 1_000_000)
    for pair in c['limits']:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError('Each limit requires [min, max]')
        integer(pair[0], 'lower limit', -HARD_LIMIT, -1)
        integer(pair[1], 'upper limit', 1, HARD_LIMIT)
    for key in SPEED_FIELDS:
        integer(c[key], key, 1, 100 if key == 'calibration_speed' else MAX_RATE)
    for key in ('jog_segment_steps', 'pitch_segment_steps'):
        integer(c[key], key, 1, 100)
    integer(c['calibration_segment_steps'], 'calibration_segment_steps', 1, 20)
    integer(c['calibration_travel'], 'calibration_travel', 1, 2000)
    integer(c['log_hz'], 'log_hz', 1, 20)
    if type(c['A']) not in (int, float) or not 0 <= c['A'] <= 2:
        raise ValueError('A must be finite and between 0 and 2')
    if c['A'] * c['jog_speed'] > MAX_RATE:
        raise ValueError('A × cable jog speed exceeds 1000 pulses/s')
    for key in ('curl_left_target', 'curl_right_target'):
        check_target(c[key], c, allow_planar=True)
    if not isinstance(c['presets'], dict) or set(c['presets']) != {'1', '2', '3'}:
        raise ValueError('Provide presets 1, 2 and 3')
    for key, preset in c['presets'].items():
        if not isinstance(preset, dict) or not isinstance(preset['name'], str) or not preset['name'].strip():
            raise ValueError(f'Preset {key} needs a name')
        integer(preset['repeat'], f'Preset {key} repeat', 1, 100)
        integer(preset['dwell_ms'], f'Preset {key} dwell_ms', 0, 60000)
        if 'speed' in preset:
            integer(preset['speed'], f'Preset {key} speed', 1, MAX_RATE)
        points = preset['waypoints']
        if not isinstance(points, list) or not 1 <= len(points) <= 100:
            raise ValueError(f'Preset {key} requires 1–100 waypoints')
        for point in points:
            check_target(point, c, allow_planar=True)
    return c


def load_config(path):
    return validate_config(json.loads(Path(path).read_text(encoding='utf-8')))


def manual_vector(keys, a):
    pitch = int('Up' in keys) - int('Down' in keys)
    if 'Left' in keys or 'Right' in keys:
        if 'Left' in keys and 'Right' in keys:
            return (0, 0, pitch)
        return (1, -a, pitch) if 'Left' in keys else (-a, 1, pitch)
    return (int('r' in keys) - int('e' in keys),
            int('m' in keys) - int('n' in keys), pitch)


def cap_pitch_rate(position, target, rate, pitch_speed):
    delta = [abs(end - start) for start, end in zip(position, target)]
    return min(rate, pitch_speed * max(delta) // delta[2]) if delta[2] else rate


class JogPlanner:
    """Carry fractions across completed segments with the same key combination."""
    def __init__(self):
        self.remainder = [0.0] * 3

    def next(self, position, vector, cfg):
        cable = any(vector[:2])
        pitch = bool(vector[2])
        cable_time = cfg['jog_segment_steps'] / cfg['jog_speed'] if cable else math.inf
        pitch_time = cfg['pitch_segment_steps'] / cfg['pitch_speed'] if pitch else math.inf
        # Keep at least one dominant pulse possible when mixing very different axes.
        rates = (vector[0] * cfg['jog_speed'], vector[1] * cfg['jog_speed'],
                 vector[2] * cfg['pitch_speed'])
        duration = min(cable_time, pitch_time)
        delta = []
        for i, rate in enumerate(rates):
            value = rate * duration + self.remainder[i]
            whole = math.trunc(round(value, 10))
            self.remainder[i] = value - whole
            delta.append(whole)
        if pitch and not cable:
            lo, hi = cfg['limits'][2]
            allowed = max(lo, min(hi, position[2] + delta[2])) - position[2]
            if not allowed:
                raise ValueError('Pitch is at its travel limit.')
            delta[2] = allowed
            return (*position[:2], position[2] + allowed), cfg['pitch_speed']
        target = check_target(tuple(p + d for p, d in zip(position, delta)), cfg)
        speed = max(1, min(MAX_RATE, round(max(map(abs, delta)) / duration)))
        return target, cap_pitch_rate(position, target, speed, cfg['pitch_speed'])


def action(key, cfg):
    if key in ('j', 'l'):
        field = 'curl_left_target' if key == 'j' else 'curl_right_target'
        return [(tuple(cfg[field]), cfg['curl_speed'], 0)]
    if key == 'h':
        return [((0, 0, 0), cfg['curl_speed'], 0)]
    preset = cfg['presets'][key]
    rate = preset.get('speed', cfg['preset_speed'])
    return [(tuple(t), rate, preset['dwell_ms'] / 1000)
            for _ in range(preset['repeat']) for t in preset['waypoints']]
