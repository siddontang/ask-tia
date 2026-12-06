"""Drive the badge over USB serial for on-device checks (dev tool; opening the port resets the badge).

Usage: python3 tools/drive.py WORD...   e.g.  wait=8 1 wait=2 shot=home
  wait=S  print app log lines for S seconds     shot=NAME  save a screenshot to backups/shots/NAME.jpg
  any other text is sent as console keys (see components/sdgoods_board/src/sdgoods_console.c:
  1 tap centre, 6 tap (180,300), 8 tap (180,55), 2 swipe down, 3 swipe up, ...)
"""
import glob, re, sys, time
from pathlib import Path
import serial
out = Path(__file__).resolve().parents[1] / "build/shots"
out.mkdir(parents=True, exist_ok=True)
port=serial.Serial(port=None,baudrate=115200,timeout=.15)
port.dtr=False
port.rts=False
port.port=sorted(glob.glob('/dev/cu.usbmodem*'))[0]
port.open()
def safe(line):
    if any(k in line for k in (b'Project name:',b'App version:',b'Loaded app from partition',b'tia_link: ',b'serial rx',b'console',b'launcher',b'LAUNCH',b'Guru Meditation',b'Backtrace:',b'screenshot not',b'SDGOODS-CAPS:',b'AGENT-CAPS:',b'boot: ESP-IDF',b'watchdog',b'assert failed')):
        print(line.decode(errors='replace').strip()[:235],flush=True)
def shot(name):
    port.write(b's')
    end=time.monotonic()+7
    while time.monotonic()<end:
        line=port.readline()
        safe(line)
        m=re.search(rb'===SHOT-BEGIN w=(\d+) h=(\d+).*fmt=(\d+).*bytes=(\d+)===',line)
        if not m: continue
        n=int(m[4])
        if not (100<n<=360*360*2 and (int(m[1]),int(m[2]),int(m[3]))==(360,360,1)):
            raise ValueError(m.groups())
        b=bytearray()
        while len(b)<n and time.monotonic()<end:
            b.extend(port.read(n-len(b)))
        if len(b)!=n or b[:2]!=b'\xff\xd8' or b[-2:]!=b'\xff\xd9': raise RuntimeError('Incomplete JPEG')
        (out/(name+'.jpg')).write_bytes(b)
        print('Captured',name,len(b),flush=True)
        return
    raise RuntimeError('No screenshot returned')
try:
    for word in sys.argv[1:]:
        if word.startswith('shot='): shot(word[5:])
        elif word.startswith('wait='):
            end=time.monotonic()+float(word[5:])
            while time.monotonic()<end: safe(port.readline())
        else: port.write(word.encode())
finally: port.close()
