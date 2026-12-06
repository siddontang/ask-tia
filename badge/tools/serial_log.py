#!/usr/bin/env python3
"""Print the badge's serial log for N seconds (opening the port resets the badge).
    python3 tools/serial_log.py /dev/cu.usbmodem101 30 [--no-reset]"""
import sys, time, serial
port, secs = sys.argv[1], float(sys.argv[2])
s = serial.Serial(port, 115200, timeout=0.2)
if "--no-reset" not in sys.argv:
    s.dtr = False; s.rts = True; time.sleep(0.1); s.rts = False
end = time.time() + secs
while time.time() < end:
    line = s.readline()
    if line: print(line.decode(errors="replace").rstrip(), flush=True)
