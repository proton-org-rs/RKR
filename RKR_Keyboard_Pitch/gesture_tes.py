#!/usr/bin/env python3
"""RKR camera test. Place beside gesture_config.json and run gesture_test.py --sim."""
from copy import deepcopy
from dataclasses import dataclass
import argparse
import json
import math
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from controller import Controller
from motion import HARD_LIMIT, MAX_RATE, cap_pitch_rate, manual_vector
from transport import CommandRejected, SerialLink, SimLink

HERE = Path(__file__).resolve().parent
DEFAULT_PROFILE = HERE / 'gesture_config.json'
DEFAULTS = {
    'gesture_config_version': 1,
    'motor_signs': [1, 1, 1],
    'steps_per_revolution': [800, 800, 800],
    'limits': [[-10060, 10560], [-10060, 10600], [-100, 100]],
    'pitch_only': False, 'pitch_speed': 60, 'pitch_ratio': 1.0, 'pitch_sign': 1,
    'hand_distance_m': 0.5, 'height_mark_m': 0.1, 'height_mark_min_px': 12,
    'pitch_deadband_deg': 0.6, 'pitch_filter_gain': 0.30, 'pitch_overshoot_pulses': 2,
    'jog_speed': 100, 'A': 1.0, 'segment_ms': 100,
    'fist_start_deg': 35.0, 'fist_full_deg': 88.0, 'fist_exponent': 1.6,
    'face_threshold': 0.48, 'flip_window_ms': 1000, 'face_dwell_ms': 65,
    'reopen_hold_ms': 100, 'tracking_timeout_ms': 240,
    'calibration_speed': 40, 'calibration_segment_steps': 5, 'calibration_travel': 200,
    'camera_index': 0, 'detection_confidence': 0.60, 'presence_confidence': 0.65,
    'tracking_confidence': 0.60,
}
FIRMWARE_FIELDS = ('motor_signs', 'limits', 'calibration_travel')
CAMERA_FIELDS = ('camera_index', 'detection_confidence', 'presence_confidence', 'tracking_confidence')

# (config path, display label, lower bound, upper bound)
FIELDS = {
    'Pitch': [
        (('pitch_only',), 'Pitch only', None, None),
        (('pitch_speed',), 'Pitch maximum (pulses/s)', 1, MAX_RATE),
        (('pitch_ratio',), 'Motor turns per joint turn', 0.01, 1000),
        (('pitch_sign',), 'Map height to pitch (+1 / −1)', -1, 1),
        (('steps_per_revolution', 2), 'Pitch motor pulses / rev', 1, 1_000_000),
        (('motor_signs', 2), 'Pitch motor direction (+1 / −1)', -1, 1),
        (('limits', 2, 0), 'Pitch minimum (pulses)', -HARD_LIMIT, -1),
        (('limits', 2, 1), 'Pitch maximum (pulses)', 1, HARD_LIMIT),
        (('hand_distance_m',), 'Horizontal hand distance (m)', 0.05, 10),
        (('pitch_deadband_deg',), 'Horizontal deadband (°)', 0, 30),
        (('pitch_filter_gain',), 'Response gain (1 = unfiltered)', 0.01, 1),
        (('pitch_overshoot_pulses',), 'Replan tolerance (pulses)', 0, 100),
    ],
    'Cables': [
        (('jog_speed',), 'Full-fist speed (pulses/s)', 1, MAX_RATE),
        (('A',), 'Release-to-wind ratio', 0, 2),
        (('segment_ms',), 'Move segment (ms)', 25, 250),
        *[
            (path, f'M{axis+1} {label}', lo, hi)
            for axis in range(2)
            for path, label, lo, hi in (
                (('motor_signs', axis), 'direction (+1 / −1)', -1, 1),
                (('limits', axis, 0), 'minimum (pulses)', -HARD_LIMIT, -1),
                (('limits', axis, 1), 'maximum (pulses)', 1, HARD_LIMIT),
            )
        ],
    ],
    'Gestures': [
        (('fist_start_deg',), 'Finger bend before motion (°)', 0, 179),
        (('fist_full_deg',), 'Finger bend at full speed (°)', 1, 180),
        (('fist_exponent',), 'Fist curve exponent', 0.1, 8),
        (('face_threshold',), 'Palm facing threshold', 0.10, 0.99),
        (('flip_window_ms',), 'Maximum flip time (ms)', 150, 3000),
        (('face_dwell_ms',), 'Stable face time (ms)', 20, 500),
        (('reopen_hold_ms',), 'Open palm to resume (ms)', 0, 1000),
        (('tracking_timeout_ms',), 'Disarm on tracking loss (ms)', 70, 500),
    ],
    'Setup': [
        (('height_mark_m',), 'Upper calibration mark (m)', 0.01, 2),
        (('height_mark_min_px',), 'Minimum mark spacing (pixels)', 3, 120),
        (('calibration_speed',), 'Pitch setup speed (pulses/s)', 1, 100),
        (('calibration_segment_steps',), 'Pitch setup jog (pulses)', 1, 20),
        (('calibration_travel',), 'Pitch setup travel ± (pulses)', 1, 2000),
        (('camera_index',), 'Camera index', 0, 32),
        (('detection_confidence',), 'Hand detection confidence', 0.01, 0.99),
        (('presence_confidence',), 'Hand presence confidence', 0.01, 0.99),
        (('tracking_confidence',), 'Tracking confidence', 0.01, 0.99),
    ],
}
MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/hand_landmarker/'
             'hand_landmarker/float16/1/hand_landmarker.task')



def field_value(cfg, path):
    for key in path:
        cfg = cfg[key]
    return cfg


def set_field(cfg, path, value):
    field_value(cfg, path[:-1])[path[-1]] = value


def validate_profile(cfg):
    if not isinstance(cfg, dict) or type(cfg.get('gesture_config_version')) is not int or cfg['gesture_config_version'] != 1:
        raise ValueError('Select a gesture profile (gesture_config.json).')
    for fields in FIELDS.values():
        for path, label, lo, hi in fields:
            try:
                value = field_value(cfg, path)
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError(f'Missing or invalid setting: {label}.') from exc
            kind = type(field_value(DEFAULTS, path))
            valid_types = (float, int) if kind is float else (kind,)
            if type(value) not in valid_types:
                raise ValueError(f'{label} requires {kind.__name__}.')
            if lo is not None and not lo <= value <= hi:
                raise ValueError(f'{label} must be between {lo} and {hi}.')
            if path[0] in ('motor_signs', 'pitch_sign') and value == 0:
                raise ValueError(f'{label} must be −1 or +1.')
    for key in ('motor_signs', 'steps_per_revolution', 'limits'):
        if not isinstance(cfg[key], list) or len(cfg[key]) != 3:
            raise ValueError(f'{key} must have three axis entries.')
    if any(not isinstance(pair, list) or len(pair) != 2 for pair in cfg['limits']):
        raise ValueError('Each travel limit needs a minimum and a maximum.')
    if cfg['A'] * cfg['jog_speed'] > MAX_RATE:
        raise ValueError(f'Cable speed × release ratio exceeds the firmware cap of {MAX_RATE} pulses/s.')
    if cfg['fist_start_deg'] >= cfg['fist_full_deg']:
        raise ValueError('Full-speed finger bend must be greater than the bend before motion.')
    if 2 * cfg['face_dwell_ms'] >= cfg['flip_window_ms']:
        raise ValueError('Maximum flip time must exceed twice the stable face time.')
    return cfg


def save_profile(path, cfg):
    staged = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
            staged = Path(output.name)
            json.dump(cfg, output, indent=2, allow_nan=False)
            output.write('\n')
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def load_profile(path):
    if path == DEFAULT_PROFILE and not path.exists():
        save_profile(path, DEFAULTS)
    return validate_profile(json.loads(path.read_text(encoding='utf-8')))


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def subtract(a, b):
    return tuple(x - y for x, y in zip(a, b))


def bend_degrees(a, b, c):
    first, second = subtract(b, a), subtract(c, b)
    norm = math.hypot(*first) * math.hypot(*second)
    if norm < 1e-10:
        raise ValueError('Degenerate finger landmarks')
    cosine = sum(x * y for x, y in zip(first, second)) / norm
    return math.degrees(math.acos(clamp(cosine, -1, 1)))


def closure_fraction(bend, cfg):
    start, full = cfg['fist_start_deg'], cfg['fist_full_deg']
    return clamp((bend - start) / (full - start), 0, 1) ** cfg['fist_exponent']


@dataclass(frozen=True)
class Hand:
    x: float
    y: float
    facing: float
    bend: float
    side: str


def read_hand(result, width, height):
    if len(result.hand_landmarks) != 1 or not result.handedness[0]:
        return None
    image = result.hand_landmarks[0]
    points = [(p.x, p.y, p.z) for p in result.hand_world_landmarks[0]]
    a, b = subtract(points[5], points[0]), subtract(points[17], points[0])
    normal = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
    norm = math.hypot(*normal)
    try:
        if norm < 1e-7:
            return None
        bend = sum(bend_degrees(*points[i:i+3]) for i in (5, 9, 13, 17)) / 4
        facing = normal[2] / norm
        x = width * (image[0].x + image[9].x) / 2
        y = height * (image[0].y + image[9].y) / 2
        if not all(map(math.isfinite, (x, y, facing, bend))) or not (0 <= x < width and 0 <= y < height):
            return None
        return Hand(x, y, facing, bend, result.handedness[0][0].category_name)
    except ValueError:
        return None


class Flip:
    """Toggle once after stable front -> back -> front, within the flip window."""
    def __init__(self):
        self.reverse = False
        self.reset()

    def reset(self):
        self.stage = 'seek'
        self.started = 0.0
        self.face = None
        self.since = 0.0

    def sample(self, face, now, cfg):
        if self.stage in ('turn', 'back') and now - self.started > cfg['flip_window_ms'] / 1000:
            self.reset()
        if self.face != face:
            self.face, self.since = face, now
        stable = now - self.since >= cfg['face_dwell_ms'] / 1000
        if self.stage == 'seek' and face == 'front' and stable:
            self.stage = 'ready'
        elif self.stage == 'ready' and face != 'front':
            self.stage, self.started = 'turn', now
        elif self.stage == 'turn':
            if face == 'back' and stable:
                self.stage = 'back'
            elif face == 'front' and stable:
                self.stage = 'ready'
        elif self.stage == 'back' and face == 'front' and stable:
            self.reverse = not self.reverse
            self.stage = 'ready'
            return True
        return False


@dataclass(frozen=True)
class Frame:
    when: float
    pixels: bytes
    width: int
    height: int
    hand: Hand | None


def get_model(path):
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with urlopen(MODEL_URL, timeout=12) as response, NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            data = response.read(16_000_001)
            if not 1_000_000 < len(data) <= 16_000_000:
                raise ValueError('Unexpected Hand Landmarker model download size.')
            output.write(data)
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


class Camera:
    def __init__(self, cfg, model):
        self.latest = None
        self.quit = threading.Event()
        self.settings = None
        self.configure(cfg)
        threading.Thread(target=self.run, args=(model,), daemon=True).start()

    def configure(self, cfg):
        self.settings = tuple(cfg[key] for key in CAMERA_FIELDS)
        self.latest = None
        self.status = 'Opening camera…'

    def run(self, model):
        try:
            import cv2
            import mediapipe as mp
            get_model(model)
        except Exception as exc:
            self.status = f'Camera setup error: {exc}'
            return
        while not self.quit.is_set():
            settings = self.settings
            try:
                self.capture(cv2, mp, model, settings)
            except Exception as exc:
                if settings == self.settings:
                    self.latest = None
                    self.status = f'Camera error: {exc}'
                    while settings == self.settings and not self.quit.wait(0.10):
                        pass

    def capture(self, cv2, mp, model, settings):
        index, detection, presence, tracking = settings
        cap = cv2.VideoCapture(index)
        try:
            if not cap.isOpened():
                raise RuntimeError(f'Cannot open camera {index}. Change Camera index in Setup.')
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            options = mp.tasks.vision.HandLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
                running_mode=mp.tasks.vision.RunningMode.VIDEO,
                num_hands=2,
                min_hand_detection_confidence=detection,
                min_hand_presence_confidence=presence,
                min_tracking_confidence=tracking,
            )
            stamp = 0
            with mp.tasks.vision.HandLandmarker.create_from_options(options) as detector:
                self.status = 'Camera ready'
                while not self.quit.is_set() and settings == self.settings:
                    ok, image = cap.read()
                    when = time.monotonic()
                    if not ok:
                        raise RuntimeError('Camera stopped delivering frames.')
                    stamp = max(stamp + 1, int(when * 1000))
                    height, width = image.shape[:2]
                    if width > 560:
                        image = cv2.resize(image, (560, round(560 * height / width)))
                    pixels = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
                    height, width = pixels.shape[:2]
                    result = detector.detect_for_video(
                        mp.Image(image_format=mp.ImageFormat.SRGB, data=pixels), stamp)
                    if settings == self.settings:
                        self.latest = Frame(when, pixels.tobytes(), width, height,
                                            read_hand(result, width, height))
        finally:
            cap.release()


@dataclass
class HeightReference:
    neutral_y: float
    front_sign: int
    side: str
    pixels_per_meter: float | None = None

    def angle(self, y, distance):
        height = (self.neutral_y - y) / self.pixels_per_meter
        return math.degrees(math.atan2(height, distance))


class Motion:
    def __init__(self, control):
        self.control = control
        self.target = None
        self.winding = None
        self.credit = [0.0, 0.0, 0.0]
        self.next_at = 0.0
        self.cable_direction = None

    def stop(self, disarm=False):
        self.target = self.winding = self.cable_direction = None
        self.credit = [0.0, 0.0, 0.0]
        self.next_at = 0.0
        if disarm or self.control.state.busy:
            self.control.stop(disarm=disarm)

    def pitch_target(self, angle):
        cfg = self.control.cfg
        pulses = cfg['pitch_sign'] * angle * cfg['steps_per_revolution'][2] * cfg['pitch_ratio'] / 360
        return clamp(round(pulses), *cfg['limits'][2])

    def update(self, angle, fraction, reverse, now):
        s = self.control.state
        cfg = self.control.cfg
        goal = self.pitch_target(angle)
        fraction = 0 if cfg['pitch_only'] else fraction
        winding = reverse if fraction > 0 else None
        if self.cable_direction != winding:
            self.credit[:2] = [0.0, 0.0]
            self.cable_direction = winding
        if s.busy and self.target is not None:
            tolerance = cfg['pitch_overshoot_pulses']
            pitch_overrun = ((self.target[2] > s.p3 and self.target[2] > goal + tolerance)
                             or (self.target[2] < s.p3 and self.target[2] < goal - tolerance))
            if (self.winding is not None and self.winding != winding) or pitch_overrun:
                self.stop()
            return
        if now < self.next_at:
            return
        duration = cfg['segment_ms'] / 1000
        self.next_at = now + duration

        key = 'Right' if reverse else 'Left'
        cable = [v * cfg['jog_speed'] * fraction for v in manual_vector({key}, cfg['A'])[:2]]
        error = goal - s.p3
        pitch_rate = math.copysign(cfg['pitch_speed'], error) if error else 0.0
        rates = [*cable, pitch_rate]
        delta = []
        for i, rate in enumerate(rates):
            if rate == 0 or rate * self.credit[i] < 0:
                self.credit[i] = 0.0
            exact = self.credit[i] + rate * duration
            whole = math.trunc(round(exact, 10))
            self.credit[i] = exact - whole
            delta.append(whole)
        delta[2] = clamp(delta[2], min(0, error), max(0, error))
        # Keep the cable pair coupled, even if only one cable is at its boundary.
        # Scale both deltas together to slow near the boundary.
        scale = 1.0
        for i in range(2):
            lo, hi = cfg['limits'][i]
            remaining = hi - s.position[i] if cable[i] > 0 else s.position[i] - lo
            if cable[i] and remaining <= 0:
                scale = 0.0
            elif delta[i]:
                scale = min(scale, remaining / abs(delta[i]))
        if scale < 1:
            delta[:2] = [math.trunc(step * scale) for step in delta[:2]]
            self.credit[:2] = [0.0, 0.0]
        count = max(map(abs, delta))
        if not count:
            return
        target = tuple(p + step for p, step in zip(s.position, delta))
        rate = min(MAX_RATE, round(count / duration))
        rate = cap_pitch_rate(s.position, target, rate, cfg['pitch_speed'])
        self.control.move(target, rate)
        self.target = target
        self.winding = winding if any(delta[:2]) else None


class ParameterEditor:
    def __init__(self, root, app):
        self.app = app
        self.frame = ttk.Frame(root)
        self.variables = {}
        ttk.Label(self.frame, text='Live parameters', font=('TkDefaultFont', 13, 'bold')).pack(anchor='w')
        ttk.Label(self.frame, text=app.profile.name).pack(anchor='w', pady=(0, 8))
        tabs = ttk.Notebook(self.frame, takefocus=False)
        tabs.pack(fill='both')
        for name, fields in FIELDS.items():
            page = ttk.Frame(tabs, padding=8)
            tabs.add(page, text=name)
            page.columnconfigure(0, weight=1)
            for row, (path, label, _lo, _hi) in enumerate(fields):
                value = field_value(app.control.cfg, path)
                if type(value) is bool:
                    variable = tk.BooleanVar(value=value)
                    ttk.Checkbutton(page, text='Pitch only (disable cable motion)', variable=variable,
                                    takefocus=False).grid(row=row, column=0, columnspan=2, sticky='w', pady=3)
                else:
                    variable = tk.StringVar(value=str(value))
                    ttk.Label(page, text=label).grid(row=row, column=0, sticky='w', padx=(0, 8))
                    entry = ttk.Entry(page, width=10, textvariable=variable)
                    entry.grid(row=row, column=1, sticky='ew', pady=3)
                    entry.bind('<Return>', self.apply_key)
                self.variables[path] = variable
        buttons = ttk.Frame(self.frame)
        buttons.pack(fill='x', pady=(10, 4))
        for label, callback in [('Apply live', self.apply), ('Apply & save', lambda: self.apply(save=True)),
                                ('Revert edits', self.revert)]:
            ttk.Button(buttons, text=label, takefocus=False, command=callback).pack(side='left', padx=(0, 4))
        self.message = tk.StringVar(value='Rate and gesture edits apply here. Travel and motor-direction edits disarm.')
        ttk.Label(self.frame, textvariable=self.message, wraplength=305).pack(anchor='w', pady=4)

    def apply_key(self, _event):
        self.apply()
        return 'break'

    def revert(self):
        for path, variable in self.variables.items():
            variable.set(field_value(self.app.control.cfg, path))
        self.message.set('Fields restored to the active settings.')
        self.app.root.focus_set()

    def apply(self, save=False):
        cfg = deepcopy(self.app.control.cfg)
        try:
            for fields in FIELDS.values():
                for path, label, _lo, _hi in fields:
                    value = self.variables[path].get()
                    kind = type(field_value(DEFAULTS, path))
                    try:
                        set_field(cfg, path, kind(value))
                    except (TypeError, ValueError) as exc:
                        raise ValueError(f'{label} needs a valid {"whole number" if kind is int else "number"}.') from exc
            validate_profile(cfg)
            notice = self.app.apply_profile(cfg)
        except (ValueError, CommandRejected) as exc:
            self.message.set(str(exc))
            return
        except (OSError, RuntimeError) as exc:
            self.app.fail(exc)
            return
        if save:
            try:
                save_profile(self.app.profile, cfg)
            except OSError as exc:
                self.message.set(f'{notice} Save failed: {exc}')
                return
            notice += f' Saved to {self.app.profile.name}.'
        self.message.set(notice)
        self.app.root.focus_set()


class App:
    def __init__(self, root, control, camera, args):
        self.root = root
        self.control = control
        self.camera = camera
        self.motion = Motion(control)
        self.profile = args.config
        self.flip = Flip()
        self.reference = None
        self.frame = None
        self.angle = None
        self.ready_since = None
        self.last_hand = None
        self.released = False
        self.last_key = set()
        self.release_jobs = {}
        self.closed = False
        self.title = 'SIMULATION' if args.sim else 'HARDWARE'

        root.title('RKR Gesture Testing')
        panel = ttk.Frame(root, padding=12)
        panel.pack(side='left', fill='both', expand=True)
        self.editor = ParameterEditor(root, self)
        self.editor.frame.pack(side='right', fill='both', padx=(0, 12), pady=12)
        self.banner = ttk.Label(panel, font=('TkDefaultFont', 13, 'bold'))
        self.banner.pack(anchor='w')
        self.preview = tk.Canvas(panel, width=560, height=420, bg='#17232a', highlightthickness=0)
        self.preview.pack(pady=7)
        self.preview.bind('<Button-1>', lambda _event: self.root.focus_set())
        self.metrics = ttk.Label(panel, font='TkFixedFont')
        self.metrics.pack(anchor='w')
        self.info = tk.StringVar(value='N at axle height, then U at the upper calibration mark set in Setup.')
        ttk.Label(panel, textvariable=self.info, wraplength=555).pack(anchor='w', pady=5)
        ttk.Label(panel, justify='left', text=(
            'Camera  N  Neutral at axle height     U  Upper mark\n'
            'Robot   C  Pitch setup     ↑ / ↓  Jog     Esc  Disarm     P  Pitch zero     Z  Cable zero\n'
            'Run       Enter  Arm     Space  Stop/disarm     Q  Quit (click preview for keys)'
        )).pack(anchor='w')
        root.bind('<KeyPress>', self.key)
        root.bind('<KeyRelease>', self.release_key)
        root.bind('<FocusOut>', lambda _event: root.after_idle(self.check_focus))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(25, self.tick)

    def apply_profile(self, cfg):
        old = self.control.cfg
        if old == cfg:
            return 'Settings are already active.'
        firmware_changed = any(cfg[key] != old[key] for key in FIRMWARE_FIELDS)
        camera_changed = any(cfg[key] != old[key] for key in CAMERA_FIELDS)
        scale_changed = cfg['height_mark_m'] != old['height_mark_m']
        disarm = firmware_changed or camera_changed or scale_changed or self.control.state.calibrating

        self.clear_keys()
        self.motion.stop(disarm=disarm)
        self.flip.reset()
        self.released = False
        self.ready_since = self.angle = None
        if firmware_changed:
            try:
                self.control.apply_config(cfg)
            except CommandRejected as exc:
                if str(exc) == 'position_outside_new_limits':
                    raise ValueError('Disarmed. New limits exclude the current referenced position. Previous settings remain active.') from exc
                raise RuntimeError(f'Firmware rejected settings: {exc}') from exc
        else:
            self.control.cfg = cfg

        if camera_changed:
            self.reference = self.frame = None
            self.preview.delete('all')
            self.camera.configure(cfg)
            return 'Camera restarting. Set N and U again, then arm.'
        if scale_changed:
            if self.reference:
                self.reference.pixels_per_meter = None
            return 'Upper mark changed. Set U again (or N then U), then arm.'
        if disarm:
            return 'Applied and disarmed. Press Enter to arm, or C for pitch setup.'
        if self.control.state.armed:
            return 'Applied while armed. Show the open palm to resume.'
        return 'Applied. Press Enter when ready to arm.'

    def check_focus(self):
        if self.closed:
            return
        focus = self.root.focus_displayof()
        if focus and focus.winfo_toplevel() == self.root:
            return
        self.clear_keys()
        if self.control.state.armed or self.control.state.calibrating:
            try:
                self.disarm()
                self.info.set('Window lost focus. Motion disarmed.')
            except (OSError, RuntimeError) as exc:
                self.fail(exc)

    def disarm(self):
        self.motion.stop(disarm=True)
        self.flip.reset()
        self.ready_since = self.last_hand = None
        self.released = False
        self.angle = None

    def face(self, hand):
        score = hand.facing * self.reference.front_sign
        threshold = self.control.cfg['face_threshold']
        return 'front' if score >= threshold else 'back' if score <= -threshold else 'edge'

    def mark(self, key, hand):
        cfg = self.control.cfg
        if not hand or abs(hand.facing) < cfg['face_threshold'] or closure_fraction(hand.bend, cfg):
            raise ValueError('Show one open palm toward the camera.')
        if key == 'n':
            self.reference = HeightReference(hand.y, 1 if hand.facing > 0 else -1, hand.side)
            mark_cm = cfg['height_mark_m'] * 100
            self.info.set(f'Neutral saved. Raise the palm center {mark_cm:g} cm at the same distance and press U.')
            return
        if not self.reference or hand.side != self.reference.side or self.face(hand) != 'front':
            raise ValueError('Set N first. Use the same palm facing the camera.')
        height = self.reference.neutral_y - hand.y
        min_pixels = cfg['height_mark_min_px']
        if height < min_pixels:
            raise ValueError(f'The upper mark must appear {min_pixels} pixels or more above neutral.')
        self.reference.pixels_per_meter = height / cfg['height_mark_m']
        self.info.set('Camera scale set. After setting both robot zeros, show the open palm and press Enter.')

    def key(self, event):
        key = event.keysym
        if key not in ('Escape', 'space') and isinstance(event.widget, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Notebook)):
            return
        if key in self.release_jobs:
            self.root.after_cancel(self.release_jobs.pop(key))
        if key in self.last_key:
            return
        self.last_key.add(key)
        try:
            s = self.control.state
            if key == 'q':
                self.close()
            elif key in ('Escape', 'space'):
                self.disarm()
                self.info.set('Stopped and disarmed.')
            elif key in ('n', 'u'):
                if s.armed or s.calibrating:
                    raise ValueError('Disarm before camera calibration.')
                self.mark(key, self.fresh_hand(time.monotonic()))
            elif key == 'c':
                self.disarm()
                self.control.calibration()
                self.info.set('Use Up/Down to jog pitch to horizontal. Press Esc, then P.')
            elif key in ('Up', 'Down') and s.calibrating:
                self.control.manual(self.last_key & {'Up', 'Down'})
            elif key in ('p', 'z'):
                self.control.zero('P' if key == 'p' else 'C')
                self.info.set('Pitch zero set at current angle.' if key == 'p' else 'Cable zero set at current position.')
            elif key == 'Return' and not s.armed:
                if not self.reference or not self.reference.pixels_per_meter:
                    raise ValueError('Calibrate the camera with N and U first.')
                hand = self.fresh_hand(time.monotonic())
                if (not hand or hand.side != self.reference.side or self.face(hand) != 'front'
                        or closure_fraction(hand.bend, self.control.cfg)):
                    raise ValueError('Hold the same open palm toward the camera before arming.')
                self.motion.stop()
                self.control.arm()
                self.flip.reset()
                self.last_hand = time.monotonic()
                self.info.set('Armed. Flip out and back to toggle curl direction.')
        except ValueError as exc:
            self.info.set(str(exc))
        except (OSError, RuntimeError) as exc:
            self.fail(exc)

    def clear_keys(self):
        for job in self.release_jobs.values():
            self.root.after_cancel(job)
        self.release_jobs.clear()
        self.last_key.clear()

    def release_key(self, event):
        key = event.keysym
        if key in self.last_key and key not in self.release_jobs:
            self.release_jobs[key] = self.root.after(35, lambda: self.finish_release(key))

    def finish_release(self, key):
        self.release_jobs.pop(key, None)
        self.last_key.discard(key)
        if self.control.state.calibrating and key in ('Up', 'Down'):
            try:
                self.control.manual(self.last_key & {'Up', 'Down'})
            except (OSError, RuntimeError) as exc:
                self.fail(exc)

    def fresh_hand(self, now):
        frame = self.camera.latest
        return frame.hand if frame and now - frame.when <= self.control.cfg['tracking_timeout_ms'] / 1000 else None

    def track(self, now, hand, face, fraction, sample_time):
        cfg = self.control.cfg
        if hand is None and (self.last_hand is None or now - self.last_hand > cfg['tracking_timeout_ms'] / 1000):
            self.disarm()
            self.info.set('Tracking lost. Show the open palm, then press Enter to rearm.')
            return
        if hand:
            self.last_hand = sample_time
        # Never count a missing tracking frame as one side of a flip.
        if not hand:
            self.motion.stop()
            self.flip.face = None
            self.released = False
            self.ready_since = None
            self.angle = None
            return
        if self.flip.sample(face, sample_time, cfg):
            self.info.set('Direction toggled. Open your palm to resume.')
        if face != 'front' or self.flip.stage != 'ready':
            self.motion.stop()
            self.released = False
            self.ready_since = None
            self.angle = None
            return
        if not self.released:
            if fraction:
                self.ready_since = None
                return
            if self.ready_since is None:
                self.ready_since = sample_time
            if sample_time - self.ready_since < cfg['reopen_hold_ms'] / 1000:
                return
            self.released = True
        angle = self.reference.angle(hand.y, cfg['hand_distance_m'])
        if abs(angle) < cfg['pitch_deadband_deg']:
            angle = 0
        self.angle = angle if self.angle is None else self.angle + cfg['pitch_filter_gain'] * (angle - self.angle)
        self.motion.update(self.angle, fraction, self.flip.reverse, now)

    def draw(self, frame, hand):
        self.preview.delete('all')
        header = f'P6 {frame.width} {frame.height} 255\n'.encode('ascii')
        self.image = tk.PhotoImage(data=header + frame.pixels, format='PPM')
        self.preview.config(width=frame.width, height=frame.height)
        self.preview.create_image(0, 0, image=self.image, anchor='nw')
        if self.reference:
            y = self.reference.neutral_y
            self.preview.create_line(0, y, frame.width, y, fill='#68f3ce', dash=(6, 4))
            self.preview.create_text(8, y-3, text='AXLE HEIGHT', fill='#68f3ce', anchor='sw')
            if self.reference.pixels_per_meter:
                y -= self.reference.pixels_per_meter * self.control.cfg['height_mark_m']
                self.preview.create_line(0, y, frame.width, y, fill='#ffce77', dash=(6, 4))
        if hand:
            x, y = hand.x, hand.y
            self.preview.create_oval(x-6, y-6, x+6, y+6, outline='#68f3ce', width=2)

    def tick(self):
        if self.closed:
            return
        try:
            self.control.tick()
            now = time.monotonic()
            cfg = self.control.cfg
            frame = self.camera.latest
            hand = frame.hand if frame and now - frame.when <= self.control.cfg['tracking_timeout_ms'] / 1000 else None
            ref = self.reference
            tracked = hand if hand and ref and hand.side == ref.side else None
            face = self.face(tracked) if tracked else '—'
            fraction = closure_fraction(hand.bend, cfg) if hand else 0.0
            if self.control.state.armed:
                self.track(now, tracked, face, fraction, frame.when if frame else now)
            else:
                self.released = False
            s = self.control.state
            if frame is not self.frame and frame:
                self.draw(frame, hand)
                self.frame = frame
            mode = 'PITCH SETUP' if s.calibrating else 'ARMED' if s.armed else 'DISARMED'
            label = f'{self.title} / PITCH ONLY' if cfg['pitch_only'] else self.title
            self.banner.config(text=f'{label}   |   {mode}   |   CURL {"RIGHT" if self.flip.reverse else "LEFT"}')
            target = ref.angle(tracked.y, cfg['hand_distance_m']) if tracked and ref.pixels_per_meter and face == 'front' else None
            pitch_text = '—' if target is None else f'{target:+.1f}° → {self.motion.pitch_target(target):+d} pulses'
            cable_pps = 0 if cfg['pitch_only'] or face != 'front' else round(fraction * cfg['jog_speed'])
            camera_text = self.camera.status if not hand else (
                f'{face}  |  bend {hand.bend:.0f}°  |  fist {fraction:.0%}  |  curl {cable_pps} pps')
            self.metrics.config(text=(
                f'Pitch target {pitch_text}   |   Counts M1 {s.p1:+d}  M2 {s.p2:+d}  Pitch {s.p3:+d}\n'
                f'Zeros   cables {"set" if s.cable_zero else "pending"}   pitch {"set" if s.pitch_zero else "pending"}\n'
                f'{camera_text}'
            ))
        except ValueError as exc:
            self.info.set(str(exc))
        except Exception as exc:
            self.fail(exc)
        if not self.closed:
            self.root.after(25, self.tick)

    def fail(self, exc):
        print(f'Gesture test stopped: {exc}', file=sys.stderr)
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.camera.quit.set()
        try:
            self.disarm()
        except Exception:
            pass
        finally:
            try:
                self.control.link.close()
            finally:
                self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    link_mode = parser.add_mutually_exclusive_group()
    link_mode.add_argument('--sim', action='store_true', help='Use webcam with simulated motors (default).')
    link_mode.add_argument('--port', help='Use physical motors on this serial port, e.g. /dev/ttyUSB0.')
    parser.add_argument('--config', type=Path, default=DEFAULT_PROFILE, help='Gesture profile JSON.')
    parser.add_argument('--model', type=Path, default=HERE / 'hand_landmarker.task')
    parser.add_argument('--camera', type=int)
    parser.add_argument('--pitch-only', action='store_true', default=None, help='Enable pitch without cable actuation.')
    parser.add_argument('--pitch-ratio', type=float, help='Motor shaft turns per pitch joint turn.')
    args = parser.parse_args()
    args.sim = args.port is None
    link = root = app = None
    try:
        args.config = args.config.resolve()
        cfg = load_profile(args.config)
        for field, value in (('camera_index', args.camera), ('pitch_ratio', args.pitch_ratio),
                             ('pitch_only', args.pitch_only)):
            if value is not None:
                cfg[field] = value
        validate_profile(cfg)
        root = tk.Tk()
        link = SimLink() if args.sim else SerialLink(args.port)
        control = Controller(link, cfg)
        app = App(root, control, Camera(cfg, args.model), args)
        root.mainloop()
    except Exception as exc:
        print(f'Cannot run gesture test: {exc}', file=sys.stderr)
        return 1
    finally:
        if app:
            app.close()
        else:
            if link:
                try:
                    link.request('DISARM')
                except Exception:
                    pass
                link.close()
            if root:
                root.destroy()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
