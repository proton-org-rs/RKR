#!/usr/bin/env python3
"""RKR camera test. Place beside config.json and run gesture_test.py --sim."""
from dataclasses import dataclass
import argparse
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
from motion import MAX_RATE, cap_pitch_rate, load_config, manual_vector
from transport import SerialLink, SimLink

HERE = Path(__file__).resolve().parent
HAND_DISTANCE_M = 0.50  # Horizontal distance from the pitch axle to hand plane.
HEIGHT_MARK_M = 0.10    # Distance between the two camera calibration marks.
PITCH_RATIO = 1.0       # Motor shaft turns per joint turn; 1.0 for direct drive.
PITCH_SIGN = 1           # Set -1 if positive logical pitch lowers the robot.
FIST_START_DEG = 35
FIST_FULL_DEG = 88
FIST_EXPONENT = 1.6
FACE_THRESHOLD = 0.48
FLIP_WINDOW_S = 1.0
FACE_DWELL_S = 0.065
STALE_S = 0.24
MOVE_S = 0.10
MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/hand_landmarker/'
             'hand_landmarker/float16/1/hand_landmarker.task')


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


def closure_fraction(bend):
    scaled = clamp((bend - FIST_START_DEG) / (FIST_FULL_DEG - FIST_START_DEG), 0, 1)
    return scaled ** FIST_EXPONENT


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

    def sample(self, face, now):
        if self.stage in ('turn', 'back') and now - self.started > FLIP_WINDOW_S:
            self.reset()
        if self.face != face:
            self.face, self.since = face, now
        stable = now - self.since >= FACE_DWELL_S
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
    def __init__(self, index, model):
        self.latest = None
        self.status = 'Loading camera and Hand Landmarker model…'
        self.quit = threading.Event()
        threading.Thread(target=self.run, args=(index, model), daemon=True).start()

    def run(self, index, model):
        try:
            import cv2
            import mediapipe as mp
            get_model(model)
            cap = cv2.VideoCapture(index)
            try:
                if not cap.isOpened():
                    raise RuntimeError(f'Cannot open camera {index}. Try --camera 1.')
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                options = mp.tasks.vision.HandLandmarkerOptions(
                    base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
                    running_mode=mp.tasks.vision.RunningMode.VIDEO,
                    num_hands=2,
                    min_hand_detection_confidence=0.60,
                    min_hand_presence_confidence=0.65,
                    min_tracking_confidence=0.60,
                )
                stamp = 0
                with mp.tasks.vision.HandLandmarker.create_from_options(options) as detector:
                    self.status = 'Camera ready'
                    while not self.quit.is_set():
                        ok, image = cap.read()
                        when = time.monotonic()
                        if not ok:
                            raise RuntimeError('Camera stopped delivering frames.')
                        stamp = max(stamp+1, int(when*1000))
                        height, width = image.shape[:2]
                        if width > 640:
                            image = cv2.resize(image, (640, round(640 * height / width)))
                        pixels = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
                        height, width = pixels.shape[:2]
                        result = detector.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=pixels), stamp)
                        self.latest = Frame(when, pixels.tobytes(), width, height, read_hand(result, width, height))
            finally:
                cap.release()
        except Exception as exc:
            self.latest = None
            self.status = f'Camera error: {exc}'


@dataclass
class HeightReference:
    neutral_y: float
    front_sign: int
    side: str
    pixels_per_meter: float | None = None

    def angle(self, y):
        height = (self.neutral_y - y) / self.pixels_per_meter
        return math.degrees(math.atan2(height, HAND_DISTANCE_M))


class Motion:
    def __init__(self, control, ratio, pitch_only):
        self.control = control
        self.cfg = control.cfg
        self.ratio = ratio
        self.pitch_only = pitch_only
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
        pulses = PITCH_SIGN * angle * self.cfg['steps_per_revolution'][2] * self.ratio / 360
        return clamp(round(pulses), *self.cfg['limits'][2])

    def update(self, angle, fraction, reverse, now):
        s = self.control.state
        cfg = self.cfg
        goal = self.pitch_target(angle)
        fraction = 0 if self.pitch_only else fraction
        winding = reverse if fraction > 0 else None
        if self.cable_direction != winding:
            self.credit[:2] = [0.0, 0.0]
            self.cable_direction = winding
        if s.busy and self.target is not None:
            pitch_overrun = ((self.target[2] > s.p3 and self.target[2] > goal + 2)
                             or (self.target[2] < s.p3 and self.target[2] < goal - 2))
            if (self.winding is not None and self.winding != winding) or pitch_overrun:
                self.stop()
            return
        if now < self.next_at:
            return
        self.next_at = now + MOVE_S

        key = 'Right' if reverse else 'Left'
        cable = [v * cfg['jog_speed'] * fraction for v in manual_vector({key}, cfg['A'])[:2]]
        error = goal - s.p3
        pitch_rate = math.copysign(cfg['pitch_speed'], error) if error else 0.0
        rates = [*cable, pitch_rate]
        delta = []
        for i, rate in enumerate(rates):
            if rate == 0 or rate * self.credit[i] < 0:
                self.credit[i] = 0.0
            exact = self.credit[i] + rate * MOVE_S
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
        rate = min(MAX_RATE, round(count / MOVE_S))
        rate = cap_pitch_rate(s.position, target, rate, cfg['pitch_speed'])
        self.control.move(target, rate)
        self.target = target
        self.winding = winding if any(delta[:2]) else None


class App:
    def __init__(self, root, control, camera, args):
        self.root = root
        self.control = control
        self.camera = camera
        self.motion = Motion(control, args.pitch_ratio, args.pitch_only)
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
        if args.pitch_only:
            self.title += ' / PITCH ONLY'

        root.title('RKR Gesture Test')
        panel = ttk.Frame(root, padding=12)
        panel.pack(fill='both', expand=True)
        self.banner = ttk.Label(panel, font=('TkDefaultFont', 13, 'bold'))
        self.banner.pack(anchor='w')
        self.preview = tk.Canvas(panel, width=640, height=480, bg='#17232a', highlightthickness=0)
        self.preview.pack(pady=7)
        self.metrics = ttk.Label(panel, font='TkFixedFont')
        self.metrics.pack(anchor='w')
        self.info = tk.StringVar(value='N at axle height, then U with the same open palm 10 cm higher.')
        ttk.Label(panel, textvariable=self.info, wraplength=660).pack(anchor='w', pady=5)
        ttk.Label(panel, justify='left', text=(
            'Camera  N  Neutral at axle height     U  Hand 10 cm above neutral\n'
            'Robot   C  Pitch setup     ↑ / ↓  Jog     Esc  Disarm     P  Pitch zero     Z  Cable zero\n'
            'Run       Enter  Arm     Space  Stop/disarm     Q  Quit'
        )).pack(anchor='w')
        root.bind('<KeyPress>', self.key)
        root.bind('<KeyRelease>', self.release_key)
        root.bind('<FocusOut>', lambda _event: root.after_idle(self.check_focus))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(25, self.tick)

    def check_focus(self):
        if self.closed or self.root.focus_displayof():
            return
        self.clear_keys()
        if self.control.state.armed or self.control.state.calibrating:
            self.disarm()
            self.info.set('Window lost focus. Motion disarmed.')

    def disarm(self):
        self.motion.stop(disarm=True)
        self.flip.reset()
        self.ready_since = self.last_hand = None
        self.released = False
        self.angle = None

    def face(self, hand):
        score = hand.facing * self.reference.front_sign
        return 'front' if score >= FACE_THRESHOLD else 'back' if score <= -FACE_THRESHOLD else 'edge'

    def mark(self, key, hand):
        if not hand or abs(hand.facing) < FACE_THRESHOLD or closure_fraction(hand.bend):
            raise ValueError('Show one open palm toward the camera.')
        if key == 'n':
            self.reference = HeightReference(hand.y, 1 if hand.facing > 0 else -1, hand.side)
            self.info.set('Neutral saved. Raise the palm center exactly 10 cm at the same distance and press U.')
            return
        if not self.reference or hand.side != self.reference.side or self.face(hand) != 'front':
            raise ValueError('Set N first. Use the same palm facing the camera.')
        height = self.reference.neutral_y - hand.y
        if height < 12:
            raise ValueError('The upper mark must appear at least 12 pixels above neutral. Check camera framing.')
        self.reference.pixels_per_meter = height / HEIGHT_MARK_M
        self.info.set('Camera scale set. After setting both robot zeros, show the open palm and press Enter.')

    def key(self, event):
        key = event.keysym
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
                        or closure_fraction(hand.bend)):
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
        return frame.hand if frame and now - frame.when <= STALE_S else None

    def track(self, now, hand, face, fraction, sample_time):
        if hand is None and (self.last_hand is None or now - self.last_hand > STALE_S):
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
        if self.flip.sample(face, sample_time):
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
            if sample_time - self.ready_since < 0.10:
                return
            self.released = True
        angle = self.reference.angle(hand.y)
        if abs(angle) < 0.6:
            angle = 0
        self.angle = angle if self.angle is None else self.angle + 0.30 * (angle - self.angle)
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
                y -= self.reference.pixels_per_meter * HEIGHT_MARK_M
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
            frame = self.camera.latest
            hand = frame.hand if frame and now - frame.when <= STALE_S else None
            ref = self.reference
            tracked = hand if hand and ref and hand.side == ref.side else None
            face = self.face(tracked) if tracked else '—'
            fraction = closure_fraction(hand.bend) if hand else 0.0
            if self.control.state.armed:
                self.track(now, tracked, face, fraction, frame.when if frame else now)
            else:
                self.released = False
            s = self.control.state
            if frame is not self.frame and frame:
                self.draw(frame, hand)
                self.frame = frame
            mode = 'PITCH SETUP' if s.calibrating else 'ARMED' if s.armed else 'DISARMED'
            self.banner.config(text=f'{self.title}   |   {mode}   |   CURL {"RIGHT" if self.flip.reverse else "LEFT"}')
            target = ref.angle(tracked.y) if tracked and ref.pixels_per_meter and face == 'front' else None
            pitch_text = '—' if target is None else f'{target:+.1f}° → {self.motion.pitch_target(target):+d} pulses'
            cable_pps = 0 if self.motion.pitch_only or face != 'front' else round(fraction * self.control.cfg['jog_speed'])
            camera_text = self.camera.status if not hand else f'{face}  |  fist {fraction:.0%}  |  curl request {cable_pps} pps'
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
    parser.add_argument('--config', type=Path, default=HERE / 'config.json')
    parser.add_argument('--model', type=Path, default=HERE / 'hand_landmarker.task')
    parser.add_argument('--camera', type=int, default=0)
    parser.add_argument('--pitch-only', action='store_true', help='Enable pitch without cable actuation.')
    parser.add_argument('--pitch-ratio', type=float, default=PITCH_RATIO, help='Motor shaft turns per pitch joint turn.')
    args = parser.parse_args()
    args.sim = args.port is None
    if not math.isfinite(args.pitch_ratio) or args.pitch_ratio <= 0:
        parser.error('--pitch-ratio must be a finite positive number.')
    link = root = app = None
    try:
        cfg = load_config(args.config)
        root = tk.Tk()
        link = SimLink() if args.sim else SerialLink(args.port)
        control = Controller(link, cfg)
        app = App(root, control, Camera(args.camera, args.model), args)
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
