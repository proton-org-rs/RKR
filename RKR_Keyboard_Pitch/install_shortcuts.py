#!/usr/bin/env python3
"""Install desktop shortcuts for the local RKR Keyboard release."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

MODES = {'testing': 'RKR Keyboard - Testing', 'operation': 'RKR Keyboard - Operation'}


def desktop_entry_value(value):
    if any(character in value for character in ('\n', '\r', '\t')):
        raise ValueError('Move the project to a directory without control characters in its path.')
    return value.replace('\\', '\\\\')


def desktop_exec_arg(value):
    # Quote for Exec parsing, then escape backslashes for desktop-entry parsing.
    # Literal percent signs must survive Exec field-code expansion.
    value = value.replace('%', '%%')
    value = ''.join('\\' + char if char in '\\"$`' else char for char in value)
    return desktop_entry_value('"' + value + '"')


def linux_desktop_directory():
    locator = shutil.which('xdg-user-dir')
    home = Path.home()
    if locator:
        result = subprocess.run([locator, 'DESKTOP'], capture_output=True, text=True, check=False)
        location = Path(result.stdout.rstrip('\r\n'))
        if result.returncode == 0 and location.is_absolute() and location != home:
            return location
    return home / 'Desktop'


def install_linux(project):
    desktop = linux_desktop_directory()
    desktop.mkdir(parents=True, exist_ok=True)
    for mode, label in MODES.items():
        launcher = desktop_exec_arg(str(project / f'launch_{mode}.sh'))
        entry = desktop / f'rkr-keyboard-{mode}.desktop'
        entry.write_text(
            '[Desktop Entry]\n'
            'Type=Application\n'
            f'Name={label}\n'
            f'Exec=/bin/bash {launcher}\n'
            f'Path={desktop_entry_value(str(project))}\n'
            'Icon=input-gaming\n'
            'Terminal=false\n',
            encoding='utf-8',
        )
        entry.chmod(0o755)
        print(entry)


def install_windows(project):
    # Keep actual paths outside the PowerShell source, including user folder names.
    entries = {
        'project': str(project),
        'target': str(project / '.venv' / 'Scripts' / 'pythonw.exe'),
        'shortcuts': [{
            'name': label,
            'arguments': subprocess.list2cmdline([str(project / 'keyboard_control.py'), '--mode', mode]),
        } for mode, label in MODES.items()],
    }
    powershell = r'''
$ErrorActionPreference = 'Stop'
$entries = ConvertFrom-Json -InputObject $env:RKR_SHORTCUT_DATA
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
if (-not $desktop) { throw 'Windows did not return a Desktop folder.' }
$shell = New-Object -ComObject WScript.Shell
foreach ($entry in $entries.shortcuts) {
    $path = Join-Path $desktop ($entry.name + '.lnk')
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = $entries.target
    $shortcut.Arguments = $entry.arguments
    $shortcut.WorkingDirectory = $entries.project
    $shortcut.Description = $entry.name
    $shortcut.Save()
    Write-Output $path
}
'''
    command = base64.b64encode(powershell.encode('utf-16-le')).decode('ascii')
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', command],
                   check=True, env={**os.environ, 'RKR_SHORTCUT_DATA': json.dumps(entries)})


def main():
    project = Path(__file__).resolve().parent
    try:
        if sys.platform.startswith('linux'):
            install_linux(project)
        elif os.name == 'nt':
            install_windows(project)
        else:
            raise ValueError('Shortcut installation is supported on Linux and Windows.')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'Shortcut installation failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
