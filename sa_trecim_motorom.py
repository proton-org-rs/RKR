import serial
import time
import serial.tools.list_ports
import keyboard


def find_arduino_port():
    ports = serial.tools.list_ports.comports()

    if not ports:
        print("Nije pronađen nijedan serijski port.")
        return None

    keywords = [
        'arduino',
        'usb-serial',
        'usb serial',
        'ch340',
        'ftdi',
        'cp210',
        'ttyacm',
        'ttyusb'
    ]

    for port in ports:
        description = port.description.lower()
        manufacturer = (port.manufacturer or "").lower()
        hwid = port.hwid.lower()

        info = f"{description} {manufacturer} {hwid}"

        if any(keyword in info for keyword in keywords):
            return port.device

    print("Arduino nije automatski prepoznat.")
    print("Dostupni serijski portovi:")

    for port in ports:
        print(f"  {port.device} - {port.description}")

    return None


SERIAL_PORT = find_arduino_port()

if SERIAL_PORT is None:
    raise RuntimeError(
        "Arduino nije pronađen! Proveri USB povezivanje i serijski port."
    )

print(f"Pronađen Arduino na portu: {SERIAL_PORT}")


SERIAL_PORT = find_arduino_port()
if SERIAL_PORT is None:
    raise RuntimeError("Arduino nije pronađen!")

print(f"PORT: {SERIAL_PORT}")

STEP = 100
SPEED_VALUE = 400
INTERVAL = 0.08

arduino = None

try:
    arduino = serial.Serial(
        SERIAL_PORT,
        115200,
        timeout=0.01,
        dsrdtr=False,
        rtscts=False
    )

    arduino.dtr = False
    time.sleep(2)

    while arduino.in_waiting:
        print("BOOT:", arduino.readline().decode(errors='ignore').strip())

    arduino.reset_input_buffer()
    print("ARDUINO OK")

except Exception as e:
    print(f"TEST MODE (greška: {e})")


def send_cmd(cmd: str):
    if arduino and arduino.is_open:
        try:
            arduino.write((cmd + '\n').encode())
        except Exception as e:
            print(f"Serial greška: {e}")


send_cmd('EN1 1')
send_cmd('EN2 1')
send_cmd('EN3 1')

send_cmd(f'SPEED1 {SPEED_VALUE}')
send_cmd(f'SPEED2 {SPEED_VALUE}')


def bend(direction):
    send_cmd(f'MOVE1 {direction * STEP}')
    send_cmd(f'MOVE2 {-direction * STEP}')


def start_gear(direction):
    send_cmd(f'RUN3 {direction}')


def stop_gear():
    send_cmd('STOP3')


print("""
KONTROLA MOTORA:

STRELICA LEVO  - Savijanje levo
STRELICA DESNO - Savijanje desno

G - Zupčanik: prvi smer
H - Zupčanik: suprotni smer

SPACE - STOP SVI
Q - Izlaz
""")

last_bend_send = 0
was_bending = False

gear_direction = 0

while True:

    if arduino:
        line = arduino.readline().decode('utf-8', errors='ignore').strip()
        if line and not line.startswith('OK'):
            print(f"ARDUINO: {line}")

    now = time.time()

    if keyboard.is_pressed('space'):

        send_cmd('STOP1')
        send_cmd('STOP2')
        stop_gear()

        was_bending = False
        gear_direction = 0

        time.sleep(0.2)

    else:

        left = keyboard.is_pressed('left')
        right = keyboard.is_pressed('right')

        if left != right:
            if now - last_bend_send >= INTERVAL:
                bend(+1 if left else -1)
                last_bend_send = now

            was_bending = True

        elif was_bending:
            send_cmd('STOP1')
            send_cmd('STOP2')
            was_bending = False

        gear_forward = keyboard.is_pressed('g')
        gear_backward = keyboard.is_pressed('h')

        if gear_forward != gear_backward:
            new_direction = 1 if gear_forward else -1

            if new_direction != gear_direction:
                start_gear(new_direction)
                gear_direction = new_direction

        elif gear_direction != 0:

            stop_gear()
            gear_direction = 0

    if keyboard.is_pressed('q'):
        break

    time.sleep(0.01)

send_cmd('STOP1')
send_cmd('STOP2')
stop_gear()

if arduino:
    arduino.close()

print("GOTOVO!")
