"""Custom music (Definitive Edition): your own songs as level music.

The game streams music from sound1/2.rcf "sound\\rsd\\<h0>\\<h>.rsd", where h = 64-bit hash of the lower-case stream
name ("sounds\\music\\<name>"): h = (h * 65599) ^ c over its bytes, written as 16 hex digits, h0 = the first one
(verified on all 805 ordinary .rsd files; RESEARCH 24). Its audio is XMA, which has no open encoder. The Definitive
Edition plays loose WAV / Ogg Vorbis files instead (runtime/audio/audio_override.cpp): a stand-in .rsd whose XMA2
packets hold "marker" frames (128 bits: length, "CRWV", 32-bit sound id, 8-bit stream, 24-bit frame number) makes
its decoder take each frame's 512 samples from the file a mod lists under that id in audio\\overrides.txt
("<id hex>\\t<file under audio\\>\\t<archive>/<entry>\\t<channels>\\t<rate>").

A custom song is therefore:
  - a new stream "sounds\\music\\cott_<song>" with a stand-in .rsd (stereo, 48 kHz) as a new sound1.rcf entry,
  - a track + cue in the level's music set (copies of L1_E4's looping boss track / cue_last_fight, renamed and
    pointed at the new stream),
  - the audio file + overrides.txt in the Definitive Edition mod folder.

RSD6XMA layout (little-endian header, big-endian XMA part):
  0x000 "RSD6XMA ", u32 channels, u32 16 (bits), u32 sample rate, "****", source path (to 0x800)
  0x800 u32 0x24, u32 seek table bytes, u32 packet bytes, then an XMA2 format: u8 version 3, u8 streams 1, u8 0,
        u8 loop count, u32 loop begin, u32 loop end, u32 bytes per second, u32 block bytes (0x10000 = 32 packets),
        u32 samples encoded (frames x 512), u32 samples in source, u32 block count, u32 channel layout
  0x830 seek table: per block the samples encoded up to its end (u32); then the 2048-byte packets
"""
import math
import os
import re
import struct
import subprocess
import wave
import zlib

from . import music

SAMPLES_PER_FRAME = 512
PACKET = 2048
FRAMES_PER_PACKET = 63               # a packet header counts at most 63 frames
PACKETS_PER_BLOCK = 32
RATE, CHANNELS = 48000, 2
MARKER = 0x43525756                  # "CRWV"
TEMPLATE_LEVEL, TEMPLATE_CUE = "L1_E4", "cue_last_fight"   # a looping stereo 48 kHz track
FORMATS = ("*.wav", "*.ogg", "*.mp3", "*.flac", "*.m4a", "*.aac", "*.opus", "*.wma")
M64 = (1 << 64) - 1


def stream_hash(name):
    h = 0
    for c in name.lower().encode("latin-1"):
        h = ((h * 65599) ^ c) & M64
    return f"{h:016x}"


def rsd_entry(stream):
    """sound1.rcf entry path of a stream ("sounds\\music\\x")."""
    h = stream_hash(stream)
    return f"sound\\rsd\\{h[0]}\\{h}.rsd"


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "song"


def stream_name(song):
    return f"sounds\\music\\cott_{slug(song['name'])}"


def sound_id(stream):
    """The id the stand-in's marker frames carry (and overrides.txt lists)."""
    return zlib.crc32(stream.lower().encode("latin-1")) or 1


# -- the stand-in stream ---------------------------------------------------------------------------------
class _Bits:
    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def put(self, value, bits):
        for i in range(bits - 1, -1, -1):
            self.acc = (self.acc << 1) | ((value >> i) & 1)
            self.n += 1
            if self.n == 8:
                self.out.append(self.acc)
                self.acc, self.n = 0, 0


def _marker(sid, frame):
    b = _Bits()
    b.put(128, 15)
    b.put(MARKER, 32)
    b.put(sid, 32)
    b.put(0, 8)                      # stream 0: both channels
    b.put(frame, 24)
    b.put(0, 17)
    return bytes(b.out)


def standin_rsd(stream, samples, sid=None, channels=CHANNELS):
    """A stand-in RSD6XMA (48 kHz, stereo or mono) for `samples` samples of audio, its frames all markers.
    Mono (voice lines) uses the channel layout of the game's mono clips (0x01000001)."""
    sid = sound_id(stream) if sid is None else sid
    frames = max(1, math.ceil(samples / SAMPLES_PER_FRAME))
    packets = []
    for first in range(0, frames, FRAMES_PER_PACKET):
        n = min(FRAMES_PER_PACKET, frames - first)
        header = (n << 26) | (0 << 11) | (1 << 8) | 0        # frames, first frame at bit 0, metadata 1, skip 0
        body = b"".join(_marker(sid, first + i) for i in range(n))
        packets.append(struct.pack(">I", header) + body + b"\xff" * (PACKET - 4 - len(body)))   # 0x7FFF: padding
    blocks = math.ceil(len(packets) / PACKETS_PER_BLOCK)
    encoded = frames * SAMPLES_PER_FRAME
    seek = [min((k + 1) * PACKETS_PER_BLOCK * FRAMES_PER_PACKET, frames) * SAMPLES_PER_FRAME for k in range(blocks)]
    head = bytearray(0x800)
    path = f"d:\\cott\\{stream}.wav".encode("latin-1")[:0x100]
    head[0:0x18] = b"RSD6XMA " + struct.pack("<III", channels, 16, RATE) + b"****"
    head[0x18:0x18 + len(path)] = path
    xma = struct.pack(">3I", 0x24, 4 * blocks, PACKET * len(packets)) + bytes([3, 1, 0, 0]) + struct.pack(
        ">8I", 0, samples, RATE, PACKETS_PER_BLOCK * PACKET, encoded, samples, blocks, 0x02000201 if channels == 2 else 0x01000001)
    assert len(xma) == 0x30
    return bytes(head) + xma + struct.pack(f">{blocks}I", *seek) + b"".join(packets)


# -- the audio file ----------------------------------------------------------------------------------------
def _ogg_info(data):
    """(channels, rate, samples) of an Ogg Vorbis file (identification header + last granule position)."""
    i = data.find(b"\x01vorbis")
    if i < 0:
        raise ValueError("not an Ogg Vorbis file")
    channels, rate = data[i + 11], struct.unpack_from("<I", data, i + 12)[0]
    last = data.rfind(b"OggS")
    granule = struct.unpack_from("<q", data, last + 6)[0]
    return channels, rate, granule


def audio_info(path):
    """(channels, rate, samples) of a WAV or Ogg Vorbis file."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head == b"OggS":
        with open(path, "rb") as f:
            return _ogg_info(f.read())
    with wave.open(path, "rb") as w:
        return w.getnchannels(), w.getframerate(), w.getnframes()


def playable(path):
    """True for the formats the Definitive Edition reads itself (PCM WAV, Ogg Vorbis)."""
    try:
        audio_info(path)
        return True
    except Exception:  # noqa: BLE001
        return False


def convert(path, out_wav, vgmstream):
    """Any format vgmstream reads (MP3, FLAC, M4A...) -> a 16-bit WAV."""
    r = subprocess.run([vgmstream, "-i", "-o", out_wav, path], capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not os.path.exists(out_wav):
        raise ValueError(f"can't read {os.path.basename(path)}: {(r.stderr or r.stdout).strip()[:300]}")
    return out_wav


def samples_48k(path):
    ch, rate, n = audio_info(path)
    return int(math.ceil(n * RATE / rate)), ch, rate


# -- the music set ---------------------------------------------------------------------------------------------
def cue_name(song):
    return f"cue_cott_{slug(song['name'])}"


def add_to_script(script, level, template_script, songs):
    """The level's sound script with a track + cue per song {"name", "_samples", "_size"} (stand-in size),
    copied from the template's looping boss track. Returns (script bytes, [cue names])."""
    head, chunks = music.load(script)
    c = music.find_music(chunks, level)
    if c is None:
        raise KeyError(f"{level} has no music set")
    tgt = music.Music(c[1])
    src = music.level_music(template_script, TEMPLATE_LEVEL)
    track = src.cue_track(TEMPLATE_CUE)
    old_stream = src.track_streams(track)[0]
    traw = src.entry(track)["raw"]
    src_size = struct.unpack_from(">I", traw, traw.find(music.pstr(old_stream)) + len(music.pstr(old_stream)) + 1)[0]
    done = []
    for song in songs:
        cue, trk = cue_name(song), f"cott_{slug(song['name'])}"
        if tgt.entry(cue):
            done.append(cue)
            continue
        music.import_cue(tgt, src, TEMPLATE_CUE, cue, trk)
        e = tgt.entry(trk)
        raw = e["raw"]
        new = stream_name(song)
        i = raw.find(music.pstr(old_stream))
        j = i + len(music.pstr(old_stream))
        # after the stream name: u8 0, u32 file size, u8 6, u32 channels, u32 rate, u32 bits (template: 2, 48000)
        assert struct.unpack_from(">I", raw, j + 1)[0] == src_size
        raw = raw[:i] + music.pstr(new) + raw[j:j + 1] + struct.pack(">I", song["_size"]) + raw[j + 5:]
        e["raw"] = raw
        done.append(cue)
    c[1] = tgt.to_bytes()
    return music.dump(head, chunks), done


def overrides_line(song, audio_name):
    stream = stream_name(song)
    return f"{sound_id(stream):08x}\t{audio_name}\tsound1.rcf/{rsd_entry(stream)}\t{CHANNELS}\t{RATE}"
