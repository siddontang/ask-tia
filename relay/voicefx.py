"""Tia's voice finishing, applied to GPT-Live's audio as it streams (16 kHz mono PCM16).

GPT-Live voices can't be pitched or EQ'd, and the badge's tiny speaker loses brightness. Like the
Companion voice (a designed voice raised ~3 semitones with ffmpeg asetrate), the relay raises the pitch
with the formants moving along (reads younger and lighter), lifts the presence band and evens the level.

Pitch: WSOLA time-stretch by r = 2^(st/12), then resample by 1/r: same duration, everything r times
higher. Streaming, about 60 ms of delay. TIA_PITCH_ST (default 0) sets the shift; 0 = no shift.
"""
import os
import numpy as np
from pedalboard import Pedalboard, HighpassFilter, HighShelfFilter, PeakFilter, Compressor, Gain, Limiter

RATE = 16000


class PitchShifter:
    N, HS, TOL = 640, 160, 96            # 40 ms frames, 10 ms output hop, ±6 ms alignment search

    def __init__(self, semitones):
        self.r = 2 ** (semitones / 12)
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)      # periodic: 4 overlaps sum to 2
        self.buf = np.zeros(self.TOL + self.HS, np.float32)            # input; buf[0] is absolute self.base
        self.base, self.ana, self.prev = 0, float(self.TOL), None
        self.acc = np.zeros(self.N, np.float32)
        # Resampler: anti-alias low-pass (the shift moves energy up), then linear interpolation.
        cut = 0.92 * 0.5 / self.r
        n = np.arange(-40, 41)
        self.fir = (2 * cut * np.sinc(2 * cut * n) * np.hamming(len(n))).astype(np.float32)
        self.fhist = np.zeros(len(self.fir) - 1, np.float32)
        self.rbuf, self.rpos = np.zeros(0, np.float32), 0.0

    def _stretch(self, x):
        self.buf = np.concatenate([self.buf, x]); out = []
        N, HS, TOL = self.N, self.HS, self.TOL
        while True:
            a = int(round(self.ana)) - self.base
            if a + TOL + N > len(self.buf): break
            if self.prev is None:
                pos = a
            else:
                t = self.prev + HS - self.base
                if t + N > len(self.buf): break
                target = self.buf[t:t + N]
                lo = max(a - TOL, 0)
                seg = self.buf[lo:a + TOL + N]
                cands = np.lib.stride_tricks.sliding_window_view(seg, N)[::2]  # every 2nd lag is plenty at 16 kHz
                pos = lo + 2 * int(np.argmax(cands @ target))
            self.acc += self.buf[pos:pos + N] * self.win
            out.append(self.acc[:HS] / 2); self.acc = np.concatenate([self.acc[HS:], np.zeros(HS, np.float32)])
            self.prev = pos + self.base; self.ana += HS / self.r
            keep = min(int(self.ana) - TOL, self.prev) - self.base - 8
            if keep > 0: self.buf = self.buf[keep:]; self.base += keep
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _resample(self, y):
        z = np.concatenate([self.fhist, y]); self.fhist = z[-(len(self.fir) - 1):]
        y = np.convolve(z, self.fir, "valid").astype(np.float32)
        self.rbuf = np.concatenate([self.rbuf, y])
        m = int(np.floor((len(self.rbuf) - 1 - self.rpos) / self.r)) + 1 if len(self.rbuf) > 1 else 0
        if m <= 0: return np.zeros(0, np.float32)
        p = self.rpos + self.r * np.arange(m); p = p[p < len(self.rbuf) - 1]
        i = p.astype(int); f = (p - i).astype(np.float32)
        out = self.rbuf[i] * (1 - f) + self.rbuf[i + 1] * f
        nxt = self.rpos + self.r * len(p); drop = int(nxt)
        self.rbuf, self.rpos = self.rbuf[drop:], nxt - drop
        return out

    def __call__(self, x):
        return self._resample(self._stretch(x))


class VoiceFX:
    def __init__(self, semitones=None):
        st = float(os.environ.get("TIA_PITCH_ST", "0") if semitones is None else semitones)
        self.shift = PitchShifter(st) if st else None
        self.board = Pedalboard([
            HighpassFilter(cutoff_frequency_hz=120),
            PeakFilter(cutoff_frequency_hz=3000, gain_db=3.0, q=0.9),
            HighShelfFilter(cutoff_frequency_hz=4500, gain_db=4.0),
            Compressor(threshold_db=-22, ratio=2.5, attack_ms=5, release_ms=120),
            Gain(gain_db=4.0),
            Limiter(threshold_db=-1.5),
        ])

    def __call__(self, pcm: bytes) -> bytes:
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if self.shift: x = self.shift(x)
        if not len(x): return b""
        y = self.board.process(x[np.newaxis, :], RATE, reset=False)[0]
        return (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()
