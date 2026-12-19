"""Generate capture.wav: a short, quiet two-note chime used as the ShareX capture sound.

The notes use smooth attack/decay envelopes and stay well below full scale, so
headphones get no clicks or clipping. Re-run to regenerate the file beside this script.
"""

import math
import struct
import wave
from pathlib import Path

RATE = 48000
PEAK = 0.12  # About -18 dBFS: soft, never near clipping.
NOTES = [(1318.5, 0.000, 0.090), (1760.0, 0.055, 0.140)]  # (Hz, start s, length s): E6 then A6
LENGTH = 0.22


def sample(t: float) -> float:
    value = 0.0
    for freq, start, length in NOTES:
        local = t - start
        if 0 <= local < length:
            attack = min(1.0, local / 0.006)  # 6 ms fade-in avoids an onset click.
            decay = math.exp(-local * 28)
            tail = min(1.0, (length - local) / 0.02)  # Fade to zero before the note ends.
            value += math.sin(2 * math.pi * freq * local) * attack * decay * tail
    return value * PEAK


def main() -> None:
    target = Path(__file__).with_name("capture.wav")
    frames = b"".join(
        struct.pack("<h", round(max(-1.0, min(1.0, sample(i / RATE))) * 32767))
        for i in range(int(RATE * LENGTH))
    )
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(frames)
    print(f"Wrote {target}")


if __name__ == "__main__":
    main()
