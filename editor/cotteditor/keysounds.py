"""Timeline playback sounds for the titan studio: Sound keys (titansfx) play as the playhead passes them.

Each sound is decoded once to a WAV under Data/Working/studio_sounds (game clips through vgmstream, like the
Sounds tab's preview) and played with QSoundEffect, which mixes several at once. A game effect plays one of its
clips at random, like the game's own variations.
"""
import base64
import hashlib
import os
import random

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QSoundEffect

from cotlib import titansfx, titanvoice
from . import core

FOLDER = os.path.join(core.WORKING, "studio_sounds")


class KeySounds:
    def __init__(self, parent, gd):
        self.parent, self.gd = parent, gd
        self.files = {}          # clip name / WAV digest -> decoded WAV path (None: can't be played)
        self.voices = []         # QSoundEffect instances, reused once they have finished
        self.enabled = True

    def _clips(self, sound):
        """What a key can play: [(cache key, clip)]."""
        if "wav" in sound:
            return [(hashlib.sha1(sound["wav"].encode()).hexdigest(), dict(name="upload", wav=sound["wav"]))]
        if "clip" in sound:
            return [(sound["clip"], sound["clip"])]
        known = titanvoice.clips(self.gd)
        names = next((n for g, l, n in titansfx.layers(self.gd) if [g, l] == list(sound["layer"])), [])
        return [(n, n) for n in dict.fromkeys(names) if n in known]

    def _file(self, key, clip):
        if key not in self.files:
            path = os.path.join(FOLDER, hashlib.sha1(key.encode()).hexdigest()[:16] + ".wav")
            try:
                if not os.path.exists(path):
                    os.makedirs(FOLDER, exist_ok=True)
                    data = (base64.b64decode(clip["wav"]) if isinstance(clip, dict)
                            else titanvoice.wav(self.gd, clip, core.VGMSTREAM))
                    with open(path, "wb") as f:
                        f.write(data)
                self.files[key] = path
            except Exception:  # noqa: BLE001 - a clip that can't be decoded stays silent
                self.files[key] = None
        return self.files[key]

    def prepare(self, sounds):
        """Decode ahead of playback, so the first pass doesn't stutter."""
        for sound in sounds:
            for key, clip in self._clips(sound):
                self._file(key, clip)

    def play(self, sound):
        if not self.enabled:
            return
        choices = [p for p in (self._file(k, c) for k, c in self._clips(sound)) if p]
        if not choices:
            return
        url = QUrl.fromLocalFile(random.choice(choices))
        voice = next((v for v in self.voices if not v.isPlaying() and v.source() == url), None)
        if voice is None:
            voice = next((v for v in self.voices if not v.isPlaying()), None) if len(self.voices) >= 12 else None
            if voice is None:
                voice = QSoundEffect(self.parent)
                self.voices.append(voice)
            voice.setSource(url)
        voice.play()

    def stop(self):
        for v in self.voices:
            v.stop()


def crossed(keys, before, after):
    """Sound keys whose frame the playhead passed going from `before` to `after` (a loop wraps to 0; `before`
    None = playback just started at `after`, so a key exactly there plays too)."""
    if before is None:
        return [k for k in keys if abs(k["frame"] - after) < 1e-6]
    if after >= before:
        return [k for k in keys if before < k["frame"] <= after]
    return [k for k in keys if k["frame"] > before or k["frame"] <= after]
