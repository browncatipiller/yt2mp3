"""Finds out how an instrumental lines up with a song. Runs in the worker; needs numpy.

Both are turned into a list of when each pitch range gets louder, about 100 times per
second. The voice is missing from one of them, but drums and instruments start at the same
moments. Comparing 12 seconds of the song with every place in the instrumental shows where
that part belongs.
"""

import json
import subprocess

import numpy as np

from yt2mp3 import system, trim

RATE, STEP, SIZE = 11025, 110, 512
PER_SECOND = RATE / STEP
PART, NEXT = round(12 * PER_SECOND), round(6 * PER_SECOND)
FURTHEST = round(60 * PER_SECOND)  # how far apart the two may start
SPEEDS = (1, 0.99, 0.995, 0.997, 0.998, 0.999, 1.001, 1.002, 1.003, 1.005, 1.01)


def read_sound(path: str) -> np.ndarray:
    result = subprocess.run(
        [trim.ffmpeg(), "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
         "-ar", str(RATE), "-f", "f32le", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=system.NO_WINDOW,
    )
    sound = np.frombuffer(result.stdout[:len(result.stdout) // 4 * 4], "<f4")
    if len(sound) < PART * STEP + SIZE:
        raise ValueError("too short to compare")
    return sound


def starts(sound: np.ndarray) -> np.ndarray:
    """How much louder each of about 20 pitch ranges gets, at every step."""
    window = np.hanning(SIZE).astype("f4")
    edges = np.unique(np.geomspace(2, SIZE // 2, 21).astype(int))
    count, levels = (len(sound) - SIZE) // STEP, []
    views = np.lib.stride_tricks.sliding_window_view(sound, SIZE)[::STEP]
    for first in range(0, count, 4000):
        pitches = np.abs(np.fft.rfft(views[first:min(count, first + 4000)] * window))
        levels.append(np.stack(
            [pitches[:, a:b].mean(1) for a, b in zip(edges, edges[1:])], axis=1
        ))
    louder = np.maximum(0, np.diff(np.log(np.concatenate(levels) + 1e-3), axis=0))
    louder -= louder.mean(0)
    return (louder / (louder.std(0) + 1e-6)).astype("f4")


def stretched(data: np.ndarray, speed: float) -> np.ndarray:
    """Makes it longer (above 1) or shorter."""
    if speed == 1:
        return data
    at = np.arange(0, len(data) - 1, 1 / speed)
    whole = at.astype(int)
    part = (at - whole)[:, None].astype("f4")
    return data[whole] * (1 - part) + data[whole + 1] * part


def compare(song: np.ndarray, other: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """For each part of the song: its start, and how alike (0 to 1) every place is."""
    size = 1 << (len(other) + PART).bit_length()
    spectrum = np.fft.rfft(other, size, axis=0)
    energy = np.concatenate([[0], np.cumsum((other ** 2).sum(1), dtype="f8")])
    energy = energy[PART:] - energy[:-PART]
    result = []
    for first in range(0, len(song) - PART + 1, NEXT):
        part = song[first:first + PART]
        products = (np.conj(np.fft.rfft(part, size, axis=0)) * spectrum).sum(1)
        alike = np.fft.irfft(products, size)[:len(energy)]
        result.append((first, alike / np.sqrt((part ** 2).sum() * energy + 1e-6)))
    return result


def average(parts: list) -> np.ndarray:
    """How alike they are for each shift from -FURTHEST to FURTHEST, over the whole song."""
    total, count = np.zeros(2 * FURTHEST), np.zeros(2 * FURTHEST)
    for first, alike in parts:
        a, b = max(0, FURTHEST - first), min(2 * FURTHEST, len(alike) - first + FURTHEST)
        if a < b:
            total[a:b] += alike[a + first - FURTHEST:b + first - FURTHEST]
            count[a:b] += 1
    return np.where(count > len(parts) / 2, total / np.maximum(count, 1), 0)


def line_up(song: np.ndarray, other: np.ndarray) -> dict:
    """Second t of the song belongs to second (t + shift) / speed of the other."""
    best = None
    for speed in SPEEDS:
        parts = compare(song, stretched(other, speed))
        curve = average(parts)
        if best is None or curve.max() > best[0].max() * 1.05:
            best = curve, speed, parts
    curve, speed, parts = best
    # A beat that repeats fits in several places. The nearest good one is most likely.
    peaks = []
    for at in np.argsort(-curve)[:4000]:
        if curve[at] < 0.9 * curve.max():
            break
        if all(abs(at - peak) > PER_SECOND / 4 for peak in peaks):
            peaks.append(int(at))
    peaks = sorted((peak - FURTHEST for peak in peaks), key=abs)
    shift, places = peaks[0], []
    for first, alike in parts:
        a, b = max(0, first + shift - 20), min(len(alike), first + shift + 21)
        if a < b:
            at = a + int(alike[a:b].argmax())
            if alike[at] >= max(0.1, 0.75 * alike.max()):
                places.append((first, at - first))
    exact, exact_speed = float(shift), speed
    if places:
        x, y = np.array(places, "f8").T
        exact = float(np.median(y))
        if len(places) >= 10 and np.ptp(y) >= 2:  # it still drifts a little
            slope, begin = np.polyfit(x, y, 1)
            if abs(slope) < 0.003 and np.abs(begin + slope * x - y).max() < 5:
                exact_speed = speed / (1 + slope)
                exact = begin * exact_speed / speed
    return {
        "fit": round(100 * len(places) / max(1, len(parts))),
        "alike": round(float(curve.max()), 3),
        "shift": round(exact / PER_SECOND, 3),
        "speed": round(float(exact_speed), 5),
        "others": sorted(round(peak / PER_SECOND, 2) for peak in peaks[1:9]),
    }


def loudness(sound: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(sound, dtype="f8"))))


def main(song: str, other: str):
    """Prints the result, or an error, as JSON."""
    try:
        a, b = read_sound(song), read_sound(other)
        result = line_up(starts(a), starts(b))
        result["volume"] = round(min(4, max(0.25, loudness(a) / (loudness(b) + 1e-9))), 3)
    except ValueError as error:
        result = {"error": str(error)}
    print(json.dumps(result))
