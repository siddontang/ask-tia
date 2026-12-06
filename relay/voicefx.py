"""Tia's voice finishing for the badge's tiny speaker, applied to GPT-Live's audio as it streams (16 kHz mono PCM16):
cut the rumble, lift the presence band so she sounds bright and clear, even out and raise the level."""
import numpy as np
from pedalboard import Pedalboard, HighpassFilter, HighShelfFilter, PeakFilter, Compressor, Gain, Limiter

RATE = 16000


class VoiceFX:
    def __init__(self):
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
        if not len(x): return b""
        y = self.board.process(x[np.newaxis, :], RATE, reset=False)[0]
        return (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()
