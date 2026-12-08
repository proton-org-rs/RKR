#!/usr/bin/env python3
"""RKR keyboard control for two cables and one pitch motor."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from controller import Controller
from motion import SPEED_FIELDS, load_config, validate_config
from transport import CommandRejected, SerialLink, SimLink

MANUAL = {'r', 'e', 'm', 'n', 'Left', 'Right', 'Up', 'Down'}
ACTIONS = {'j', 'l', 'h', '1', '2', '3'}
TICK_MS = 30


class Recorder:
    def __init__(self, directory, simulation):
        self.directory = directory
        self.mode = 'simulation' if simulation else 'hardware'
        self.file = None

    def start(self, cfg):
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
        path = self.directory / f'{stamp}.csv'
        self.file = path.open('x', newline='', encoding='utf-8')
        try:
            self.writer = csv.writer(self.file)
            self.writer.writerow(['utc', 'monotonic_s', 'mode', 'event', 'm1_pulses', 'm2_pulses',
                                  'pitch_pulses', 'm1_rev', 'm2_rev', 'pitch_motor_rev',
                                  'busy', 'armed', 'cable_zero', 'pitch_zero', 'setup', 'detail'])
            self.last_sample = float('-inf')
            self.cfg = cfg
            return path
        except Exception:
            self.stop()
            raise

    def stop(self):
        file, self.file = self.file, None
        if file:
            file.close()

    def record(self, event, state, detail=''):
        if not self.file:
            return
        now = time.monotonic()
        if event == 'STATE':
            if now - self.last_sample < 1 / self.cfg['log_hz']:
                return
            self.last_sample = now
        revolutions = [p / spr for p, spr in zip(state.position, self.cfg['steps_per_revolution'])]
        self.writer.writerow([datetime.now(timezone.utc).isoformat(), f'{now:.6f}', self.mode, event,
                              *state.position, *revolutions, int(state.busy), int(state.armed),
                              int(state.cable_zero), int(state.pitch_zero), int(state.calibrating), detail])
        self.file.flush()

    def settings(self, cfg, state):
        self.cfg = cfg
        self.record('SETTINGS', state, json.dumps(cfg, separators=(',', ':')))


class Application:
    def __init__(self, root, link, cfg, simulation, testing, config_path, log_dir):
        self.root, self.link, self.cfg = root, link, cfg
        self.config_path = config_path
        self.pressed, self.releases = set(), {}
        self.failed = self.stop_latch = self.closing = False
        self.editor = None
        self.recorder = Recorder(log_dir, simulation) if testing else None
        self.control = Controller(link, cfg, self.record)

        mode = 'Testing' if testing else 'Operation'
        root.title(f'RKR Keyboard • {mode} • {"Simulation" if simulation else "Hardware"}')
        root.minsize(710, 530)
        outer = ttk.Frame(root, padding=20)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer, text=f'RKR  /  {mode}', font=('TkDefaultFont', 21, 'bold')).pack(anchor='w')
        self.status = ttk.Label(outer, font=('TkDefaultFont', 11, 'bold'))
        self.status.pack(anchor='w', pady=(8, 10))
        self.readout = ttk.Label(outer, font=('TkFixedFont', 13), justify='left')
        self.readout.pack(anchor='w')
        controls = ttk.Frame(outer)
        controls.pack(fill='x', pady=12)
        for label, fn in [('Pitch setup · C', self.pitch_setup), ('Zero pitch · P', lambda: self.zero('P')),
                          ('Zero cables · Z', lambda: self.zero('C')), ('Arm · Enter', self.arm),
                          ('Disarm · Esc', lambda: self.stop_motion(True))]:
            ttk.Button(controls, text=label, takefocus=False,
                       command=lambda fn=fn: self.perform(fn)).pack(side='left', padx=(0, 6))
        self.notice = tk.StringVar(value='C → hold Up/Down to reach the midpoint → Esc → P. Set cable zero with Z, then arm.')
        ttk.Label(outer, textvariable=self.notice, wraplength=665).pack(anchor='w', pady=(0, 10))
        ttk.Separator(outer).pack(fill='x', pady=(0, 10))
        self.help = ttk.Label(outer, justify='left', font=('TkFixedFont', 10))
        self.help.pack(anchor='w', pady=(0, 12))
        self.refresh_help()

        self.speed_vars = {}
        self.speed_entries = []
        if testing:
            speeds = ttk.LabelFrame(outer, text='Speed in STEP pulses/s', padding=8)
            speeds.pack(fill='x')
            for col, (key, label) in enumerate(SPEED_FIELDS.items()):
                ttk.Label(speeds, text=label).grid(row=0, column=col, sticky='w', padx=(0, 8))
                var = tk.StringVar(value=str(cfg[key]))
                entry = ttk.Spinbox(speeds, width=8, from_=1, to=100 if key == 'calibration_speed' else 1000,
                                    increment=5 if key == 'calibration_speed' else 10, textvariable=var)
                entry.grid(row=1, column=col, sticky='w', padx=(0, 8))
                entry.bind('<FocusIn>', self.speed_focus)
                entry.bind('<FocusOut>', self.speed_blur)
                entry.bind('<Return>', self.speed_enter)
                self.speed_entries.append(entry)
                self.speed_vars[key] = var
            ttk.Button(speeds, text='Apply speeds', takefocus=False,
                       command=lambda: self.perform(self.apply_speeds)).grid(row=1, column=len(SPEED_FIELDS))
            tools = ttk.Frame(outer)
            tools.pack(fill='x', pady=(8, 0))
            ttk.Button(tools, text='Parameters / profiles', takefocus=False,
                       command=lambda: self.perform(self.open_editor)).pack(side='left')
            self.record_button = ttk.Button(tools, text='Start recording', takefocus=False,
                                            command=self.toggle_recording)
            self.record_button.pack(side='left', padx=8)
            self.log_status = ttk.Label(tools, text='Recording off')
            self.log_status.pack(side='left')

        root.bind('<KeyPress>', self.on_press)
        root.bind('<KeyRelease>', self.on_release)
        root.bind('<FocusOut>', self.schedule_focus_check)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.focus_set()
        self.refresh_status()
        root.after(TICK_MS, self.tick)

    def refresh_help(self):
        presets = self.cfg['presets']
        self.help.config(text=(
            'R/E  M1 tighten/release      M/N  M2 tighten/release\n'
            '←/→  Coupled cable swing     ↑/↓  Pitch jog\n'
            'J/L  Curl endpoints          H    Return all axes to zero\n'
            f'1 {presets["1"]["name"]}   2 {presets["2"]["name"]}   3 {presets["3"]["name"]}\n'
            'Space  Stop and cancel       Q    Quit'), wraplength=665)

    def refresh_status(self):
        s = self.control.state
        status = 'PITCH SETUP' if s.calibrating else 'ARMED' if s.armed else 'DISARMED'
        self.status.config(text=f'{status}  ·  {"Moving" if s.busy else "Stopped"}  ·  '
                                f'Cable zero {"set" if s.cable_zero else "pending"}  ·  '
                                f'Pitch zero {"set" if s.pitch_zero else "pending"}')
        self.readout.config(text='\n'.join(
            f'{label:5}  {p:+7,d} pulses     {p / spr:+.4f} motor rev'
            for label, p, spr in zip(('M1', 'M2', 'Pitch'), s.position, self.cfg['steps_per_revolution'])))

    def record(self, command, state):
        if not self.recorder or not self.recorder.file:
            return
        # Record individual automated moves. Sample repeated deadman jogs through STATE.
        if command.startswith(('MOVE ', 'CAL ')) and self.control.mode == 'manual':
            return
        try:
            self.recorder.record(command, state)
        except OSError as exc:
            self.recording_error(exc)

    def recording_error(self, exc):
        try:
            self.recorder.stop()
        except OSError:
            pass
        self.record_button.config(text='Start recording')
        self.log_status.config(text='Recording off')
        self.notice.set(f'Recording stopped: {exc}')

    def toggle_recording(self):
        try:
            if self.recorder.file:
                self.recorder.record('RECORDING_STOP', self.control.state)
                self.recorder.stop()
                self.record_button.config(text='Start recording')
                self.log_status.config(text='Recording off')
            else:
                path = self.recorder.start(self.cfg)
                self.recorder.settings(self.cfg, self.control.state)
                self.record_button.config(text='Stop recording')
                self.log_status.config(text=f'Recording · {path.name}')
        except OSError as exc:
            self.recording_error(exc)

    def perform(self, fn):
        if self.failed or self.closing:
            return
        try:
            fn()
        except ValueError as exc:
            self.notice.set(str(exc))
        except CommandRejected as exc:
            if str(exc) == 'position_outside_new_limits':
                self.notice.set('New limits exclude the current position. Jog inside the proposed range and retry.')
            else:
                self.fault(exc)
        except Exception as exc:
            self.fault(exc)

    def fault(self, exc):
        self.failed = True
        self.clear_keys()
        # A delayed reply can leave the request stream out of sync. DISARM is
        # best-effort here and the firmware watchdog remains active.
        try:
            self.control.stop(disarm=True)
        except Exception:
            pass
        self.notice.set(f'Controller fault: {exc}. Close and reconnect, then establish both references.')

    def clear_keys(self):
        for job in self.releases.values():
            self.root.after_cancel(job)
        self.releases.clear()
        self.pressed.clear()
        self.stop_latch = False

    @staticmethod
    def key(event):
        return event.keysym.lower() if len(event.keysym) == 1 else event.keysym

    def on_press(self, event):
        key = self.key(event)
        if key in ('space', 'Escape'):
            if key in self.releases:
                self.root.after_cancel(self.releases.pop(key))
            if key not in self.pressed:
                self.pressed.add(key)
                self.perform(lambda: self.stop_motion(key == 'Escape'))
            return 'break'
        if event.widget in self.speed_entries or key not in MANUAL | ACTIONS | {'q', 'z', 'p', 'c', 'Return'}:
            return
        if event.state & 0x000C:  # Ctrl or Alt
            return
        if key in self.releases:
            self.root.after_cancel(self.releases.pop(key))
        if key in self.pressed:
            return 'break'
        self.pressed.add(key)
        if key == 'q':
            self.close()
        elif not self.stop_latch:
            if key == 'Return':
                self.perform(self.arm)
            elif key == 'z':
                self.perform(lambda: self.zero('C'))
            elif key == 'p':
                self.perform(lambda: self.zero('P'))
            elif key == 'c':
                self.perform(self.pitch_setup)
            elif key in MANUAL:
                self.perform(self.update_manual)
            elif key in ACTIONS:
                self.perform(lambda: self.run_action(key))
        return 'break'

    def on_release(self, event):
        key = self.key(event)
        if key not in self.pressed:
            return
        if key in self.releases:
            self.root.after_cancel(self.releases[key])
        self.releases[key] = self.root.after(35, lambda: self.finish_release(key))

    def finish_release(self, key):
        self.releases.pop(key, None)
        self.pressed.discard(key)
        if not self.pressed:
            self.stop_latch = False
        if key in MANUAL and not self.stop_latch and self.control.mode == 'manual':
            self.perform(self.update_manual)

    def update_manual(self):
        if self.control.state.calibrating:
            if self.pressed & {'Up', 'Down'} or self.control.mode == 'manual':
                self.control.manual(self.pressed & {'Up', 'Down'})
        elif self.control.state.armed:
            self.control.manual(self.pressed & MANUAL)

    def stop_motion(self, disarm):
        self.stop_latch = bool(self.pressed)
        self.control.stop(disarm=disarm)
        self.notice.set('Disarmed. Release the keys before resuming.' if disarm else 'Stopped. Release the keys before resuming.')

    def arm(self):
        if self.pressed & MANUAL:
            raise ValueError('Release jog keys before arming.')
        self.control.arm()
        self.root.focus_set()
        self.notice.set('Armed. Hold a jog key or choose an action.')

    def pitch_setup(self):
        if self.pressed & MANUAL:
            raise ValueError('Release jog keys before entering pitch setup.')
        self.control.calibration()
        self.root.focus_set()
        self.notice.set('Hold Up or Down to reach the physical midpoint. Press Esc, then P.')

    def zero(self, axis):
        s = self.control.state
        if s.armed or s.calibrating or s.busy:
            raise ValueError('Press Esc before setting zero.')
        question = ('Is pitch at its physical midpoint?' if axis == 'P'
                    else 'Are both cables at their known neutral positions?')
        if messagebox.askyesno('Set reference', question + '\nThe current position will become zero.',
                               parent=self.root):
            self.control.zero(axis)
            self.notice.set('Pitch zero set.' if axis == 'P' else 'Cable zero set.')
        self.clear_keys()
        self.root.focus_set()

    def run_action(self, key):
        if self.pressed & MANUAL:
            raise ValueError('Release jog keys before starting an action.')
        self.control.start_action(key)
        self.notice.set('Action running. Space cancels.')

    def schedule_focus_check(self, _event):
        if not self.closing:
            self.root.after_idle(self.check_focus)

    def check_focus(self):
        if self.closing or self.failed:
            return
        focus = self.root.focus_displayof()
        if focus and focus.winfo_toplevel() == self.root:
            return
        self.clear_keys()
        if self.control.state.armed or self.control.state.calibrating:
            self.perform(lambda: self.control.stop(disarm=True))
            if not self.failed:
                self.notice.set('Window lost focus. Motion disarmed.')

    def speed_focus(self, _event):
        self.clear_keys()
        if self.control.state.armed or self.control.state.calibrating:
            self.perform(lambda: self.control.stop(disarm=True))
            if not self.failed:
                self.notice.set('Disarmed for speed editing. Apply, then press Enter to arm.')

    def speed_blur(self, _event):
        self.clear_keys()

    def speed_enter(self, _event):
        self.perform(self.apply_speeds)
        return 'break'

    def apply_speeds(self):
        values = {key: int(var.get()) for key, var in self.speed_vars.items()}
        self.apply_settings({**self.cfg, **values})
        self.root.focus_set()

    def apply_settings(self, raw):
        cfg = validate_config(raw)
        self.clear_keys()
        self.control.apply_config(cfg)
        self.cfg = cfg
        for key, var in self.speed_vars.items():
            var.set(str(cfg[key]))
        self.refresh_help()
        self.notice.set('Parameters applied. Press Enter to arm, or C if pitch still needs setup.')
        if self.recorder and self.recorder.file:
            try:
                self.recorder.settings(cfg, self.control.state)
            except OSError as exc:
                self.recording_error(exc)

    def open_editor(self):
        if self.editor:
            self.editor.window.lift()
            return
        self.clear_keys()
        self.control.stop(disarm=True)
        self.editor = SettingsEditor(self)

    def tick(self):
        if self.closing:
            return
        enabled = self.control.state.armed or self.control.state.calibrating
        self.perform(self.control.tick)
        if enabled and not self.failed and not (self.control.state.armed or self.control.state.calibrating):
            self.clear_keys()
            self.notice.set('Firmware disarmed. Release keys and arm again when ready.')
        self.refresh_status()
        self.root.after(TICK_MS, self.tick)

    def close(self):
        if self.closing:
            return
        self.closing = True
        try:
            self.control.stop(disarm=True)
        except Exception:
            pass
        try:
            if self.recorder:
                self.recorder.stop()
        finally:
            try:
                self.link.close()
            finally:
                self.root.destroy()


class SettingsEditor:
    def __init__(self, app):
        self.app = app
        window = self.window = tk.Toplevel(app.root)
        window.title('RKR parameters and profiles')
        window.transient(app.root)
        window.protocol('WM_DELETE_WINDOW', self.close)
        window.bind('<Escape>', lambda _event: self.close())
        window.geometry('720x650')
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Edit the live profile. Pulse targets may use [M1, M2] or [M1, M2, Pitch].',
                  wraplength=675).pack(anchor='w')
        body = ttk.Frame(frame)
        body.pack(fill='both', expand=True, pady=8)
        self.text = tk.Text(body, wrap='none', undo=True, font='TkFixedFont')
        scrollbar = ttk.Scrollbar(body, command=self.text.yview)
        scrollbar.pack(side='right', fill='y')
        self.text.config(yscrollcommand=scrollbar.set)
        self.text.pack(side='left', fill='both', expand=True)
        self.replace(app.cfg)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        for label, fn in [('Apply live', self.apply), ('Load profile…', self.load),
                          ('Save profile as…', self.save), ('Close', self.close)]:
            ttk.Button(buttons, text=label, command=fn).pack(side='left', padx=(0, 6))
        self.message = ttk.Label(frame, wraplength=675)
        self.message.pack(anchor='w', pady=(8, 0))
        window.grab_set()
        self.text.focus_set()

    def replace(self, cfg):
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', json.dumps(cfg, indent=2) + '\n')

    def read(self):
        return validate_config(json.loads(self.text.get('1.0', 'end')))

    def apply(self):
        try:
            cfg = self.read()
        except ValueError as exc:
            self.message.config(text=str(exc))
            return
        self.app.perform(lambda: self.app.apply_settings(cfg))
        self.message.config(text=self.app.notice.get())

    def load(self):
        filename = filedialog.askopenfilename(parent=self.window, initialdir=self.app.config_path.parent,
                                              filetypes=[('JSON profiles', '*.json'), ('All files', '*')])
        if filename:
            try:
                self.replace(load_config(filename))
                self.message.config(text='Profile loaded into the editor. Apply live to use it.')
            except (OSError, ValueError) as exc:
                self.message.config(text=str(exc))

    def save(self):
        try:
            cfg = self.read()
        except ValueError as exc:
            self.message.config(text=str(exc))
            return
        filename = filedialog.asksaveasfilename(parent=self.window, initialdir=self.app.config_path.parent,
                                                defaultextension='.json', filetypes=[('JSON profiles', '*.json')])
        if filename:
            path = Path(filename)
            try:
                staged = None
                try:
                    with NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as temp:
                        staged = Path(temp.name)
                        json.dump(cfg, temp, indent=2)
                        temp.write('\n')
                    staged.replace(path)
                finally:
                    if staged is not None:
                        staged.unlink(missing_ok=True)
                self.message.config(text=f'Saved {path.name}. Use --config to launch it.')
            except OSError as exc:
                self.message.config(text=str(exc))

    def close(self):
        self.window.destroy()
        self.app.editor = None
        self.app.root.focus_set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument('--sim', action='store_true', help='Explicit hardware-free simulation')
    connection.add_argument('--port', help='Serial port, e.g. /dev/ttyUSB0 or COM3')
    parser.add_argument('--mode', choices=('testing', 'operation'), default='testing')
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('--log-dir', type=Path, default=Path(__file__).with_name('logs'))
    args = parser.parse_args()
    link = root = app = None
    try:
        cfg = load_config(args.config)
        root = tk.Tk()
        root.withdraw()
        port = args.port
        if not args.sim and not port:
            port = '/dev/ttyUSB0' if sys.platform.startswith('linux') else select_port(root)
            if not port:
                return 0
        link = SimLink() if args.sim else SerialLink(port)
        app = Application(root, link, cfg, args.sim, args.mode == 'testing', args.config, args.log_dir)
        root.deiconify()
        root.focus_set()
        root.mainloop()
    except Exception as exc:
        print(f'RKR startup or application error: {exc}', file=sys.stderr)
        if root and not app:
            messagebox.showerror('Cannot open RKR Keyboard', str(exc), parent=root)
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


def select_port(root):
    from tkinter import simpledialog
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    if len(ports) == 1:
        return ports[0].device
    available = ', '.join(port.device for port in ports)
    return simpledialog.askstring('Serial port', f'Enter the Arduino COM port. Detected: {available or "none"}',
                                   parent=root)


if __name__ == '__main__':
    raise SystemExit(main())
