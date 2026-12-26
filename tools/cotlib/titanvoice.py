"""Custom titan voices, played by the game's own dialogue system (RESEARCH 35).

A titan's voice is a set of dialogue lines, each with any number of clips the game picks from at random:
    sound1.rcf sound/zscripts/char_spike.p3d    + an object chunk 0x1010007 (name, name, "obj:<key>") and a
                                                  StreamDialogue group "<name>1" (one entry per line; an entry is
                                                  volume / pitch / distance events, then SeqEventLogicOr over one
                                                  SeqEventStream per clip: stream path, .rsd size, channels, rate)
    sound1.rcf sound/zscripts/map.p3d           + Spike's non-voice rules under "obj:<key>" and, per line with
                                                  clips, its events -> PlayDialogue obj:<key> <line> (Spike's
                                                  priority / probability, so grunts play ~30% of the time as his do)
The custom titan's fight tree keeps Spike's vo_* sound events (customtitan._events), so lines play exactly when a
stock titan's would. A clip is a game stream (any sound1/2 or english.rcf clip, by name) or an uploaded WAV, which
becomes a mono stand-in stream (songs.standin_rsd) the Definitive Edition plays from audio/overrides.txt.
"""
import base64
import io
import re
import struct
import tempfile
import wave
from pathlib import Path

import numpy as np
from . import music, songs, soundmap

# line, label, events (map.p3d) that play it, Spike's rule params source event
LINES = [
    ("BattleRoar", "Battle cry", ("fightree:vo_battleroar", "battlecry")),
    ("Spawn", "Spawn", ("fightree:vo_roar_spawn",)),
    ("Special", "Special attack", ("fightree:vo_roar_specl", "fightree:vo_specialroar", "fightree:presentation_spcl")),
    ("Stunned", "Stunned", ("fightree:vo_roar_stuns",)),
    ("Jacked", "Jacked", ("fightree:vo_roar_jackd",)),
    ("JackedHeavy", "Jacked heavy", ("fightree:vo_roar_jheav",)),
    ("Snarl", "Idle", ("fightree:vo_snarl", "whine")),
    ("Effort", "Effort", ("fightree:vo_effortgrunt",)),
    ("GetHitGrunt", "Hurt", ("fightree:vo_gethitgrunt",)),
    ("BlockTaunt", "Block taunt", ("fightree:vo_blocktaunt",)),
    ("Death", "Death", ("fightree:vo_death",)),
    ("JackRoar", "Jack roar", ("fightree:presentation_roar",)),
]
HELP = {
    "BattleRoar": "Starting a fight (the game's battle cry), and the dodge pop-up attack.",
    "Spawn": "Teleporting in when it spawns.",
    "Special": "Its special attack, and the special while Crash rides it.",
    "Stunned": "Getting stunned (ready to be jacked).",
    "Jacked": "The moment Crash jacks it (the mask goes on).",
    "JackedHeavy": "Its heavy attack while Crash rides it.",
    "Snarl": "Idling and turning (half the time).",
    "Effort": "Its own attacks: combo swings, heavy, shove, attacks while jacked (about a third of the time).",
    "GetHitGrunt": "Getting hit, stunned or knocked away (about a third of the time).",
    "BlockTaunt": "Blocking and dodging.",
    "Death": "Dying.",
    "JackRoar": "The slow-motion roar after Crash jacks it.",
}
# rule params like Spike's: u32 priority, f32 probability, u8 flag (pstr speaker, pstr line follow)
PARAMS = {
    "fightree:vo_battleroar": (15, 1.0, 1), "battlecry": (15, 1.0, 1), "whine": (0, 0.5, 1),
    "fightree:vo_gethitgrunt": (0, 0.3, 1), "fightree:vo_effortgrunt": (0, 0.3, 1), "fightree:vo_snarl": (0, 0.5, 0), "fightree:vo_death": (0, 1.0, 1),
    "fightree:vo_blocktaunt": (0, 1.0, 0), "fightree:presentation_roar": (15, 1.0, 1),
    "fightree:vo_roar_spawn": (15, 1.0, 1), "fightree:vo_roar_specl": (15, 1.0, 1),
    "fightree:vo_specialroar": (15, 1.0, 1), "fightree:presentation_spcl": (15, 1.0, 1),
    "fightree:vo_roar_stuns": (15, 1.0, 1), "fightree:vo_roar_jackd": (15, 1.0, 1),
    "fightree:vo_roar_jheav": (15, 1.0, 1),
}
# The fight tree's vo_gethitgrunt fires in attacks and in hit reactions; custom titans' attack nodes get this
# same-length name instead (customtitan._split_effort), so the two can have their own clips.
HURT_EVENT, EFFORT_EVENT = b"vo_gethitgrunt", b"vo_effortgrunt"
# Battle cry (vo_battleroar) split by where it fires, also same-length renames (customtitan._split_roars):
# private nodes of custom titans {stock node: cue}; the special nodes rename every voice cue they hold.
ROAR_EVENT = b"vo_battleroar"
ROAR_NODES = {1054: b"vo_roar_spawn", 1092: b"vo_roar_jackd", 613: b"vo_roar_jheav"}
SPECIAL_NODES = (187, 669)
SPECIAL_RENAMES = {b"vo_battleroar": b"vo_roar_specl", b"vo_effortgrunt": b"vo_specialroar",
                   b"presentation_roar": b"presentation_spcl"}
# Getting stunned (770) is shared by every Strong titan: renamed for all, and every titan's vo_battleroar rule is
# copied for the new cue, so stock titans still roar there.
STUN_NODE, STUN_EVENT = 770, b"vo_roar_stuns"
# old per-node slots (runtime mixing) -> lines
OLD_SLOTS = {"Special": "Special", "Stunned": "Stunned", "Jack": "JackRoar",
             "Light hit": "GetHitGrunt", "Heavy hit": "GetHitGrunt"}
TINY_LINES = {"Effort": ["hitcrash_tiny_01", "hitcrash_tiny_02", "hitcrash_tiny_03"],
              "GetHitGrunt": ["shot_tiny_01", "shot_tiny_03", "shot_tiny_04"],
              "BattleRoar": ["tinyadds_tiny_01"], "Spawn": ["tinyadds_tiny_01"], "Special": ["tinywins_tiny_01"],
              "Stunned": ["tinywins_tiny_01"], "JackRoar": ["jacked_tiny_04"]}
BANK = "sound1.rcf::sound/zscripts/char_spike.p3d"       # Spike's bank: the line entry template
VOICE_BANK = "sound1.rcf::sound/zscripts/vocal.p3d"      # unused by the game: holds the custom voices
VOICE_FILE = "vocal.p3d"
SOURCE = "obj:Spike"
# Spike's own voice in his sound effects group (char_spike.p3d "spike"): not copied to custom titans
SKIP = {("spike", "presentation_roar"), ("spike", "spike_roar"), ("spike", "spike_get_hit_grunts"),
        ("spike", "spike_death_grunt")}
WAV_FOLDER = "sounds\\cott"


def lines(cfg):
    """{line: [clip]} of a custom titan (old per-slot voices migrated)."""
    if "voice_lines" in cfg:
        voice = cfg["voice_lines"]
        if "Effort" not in voice:           # before the split, one line played both: keep both voiced
            voice["Effort"] = list(voice.get("GetHitGrunt") or [])
        if "Spawn" not in voice:            # Battle cry used to cover all of these
            for line in ("Spawn", "Special", "Stunned", "Jacked", "JackedHeavy"):
                voice[line] = list(voice.get("BattleRoar") or [])
        return voice
    out = {name: [] for name, _l, _e in LINES}
    old = cfg.get("voices")
    if old is None and "PTRN_tiny_idle" in str(cfg.get("actions", "")):
        return {k: list(v) for k, v in {**out, **TINY_LINES}.items()}
    for slot, clip in (old or {}).items():
        line = OLD_SLOTS.get(slot, "Effort")
        if clip and clip not in out[line]:
            out[line].append(clip)
    return out


def clip_name(clip):
    return clip["name"] if isinstance(clip, dict) else clip


# -- game clips -----------------------------------------------------------------------------------------
def sound_catalog(gd):
    if not hasattr(gd, "_studio_sounds"):
        for arc in ("sound1.rcf", "sound2.rcf"):
            gd.read_archive(arc, "x")
        gd._studio_sounds = music.stream_index({arc: gd._arcs[arc] for arc in ("sound1.rcf", "sound2.rcf")})
    return gd._studio_sounds


def catalog(gd):
    if not hasattr(gd, "_dialogue"):
        gd.read_archive("english.rcf", "x")
        gd._dialogue = music.stream_index({"english.rcf": gd._arcs["english.rcf"]})
    return gd._dialogue


def clips(gd):
    """Every game clip a line can use: {name: (archive, entry)} (sound effects / creature voices, then
    English dialogue)."""
    return {**catalog(gd), **sound_catalog(gd)}


def _category(folder):
    parts = folder.lower().split("\\")
    if "character" in parts or "nis" in parts:
        return "Dialogue"
    if "enemies" in parts:
        return "Creatures"
    if "music" in parts:
        return "Music"
    if "crash" in parts:
        return "Crash"
    return "Effects"


def clip_index(gd, cache=None):
    """{name: {"folder", "category", "seconds", "archive"}} of every game clip (headers only; cached in the JSON
    file `cache`, keyed by the archives' sizes)."""
    if getattr(gd, "_clip_index", None) is not None:
        return gd._clip_index
    import json
    import os
    arcs = ("sound1.rcf", "sound2.rcf", "english.rcf")
    for arc in arcs:
        gd.read_archive(arc, "x")
    stamp = [os.path.getsize(gd._arcs[a].f.name) for a in arcs]
    if cache and os.path.exists(cache):
        try:
            saved = json.load(open(cache, encoding="utf-8"))
            if saved.get("stamp") == stamp:
                gd._clip_index = saved["clips"]
                return gd._clip_index
        except (ValueError, KeyError):
            pass
    names = clips(gd)
    out = {}
    for name, (arc, entry) in names.items():
        R = gd._arcs[arc]
        e = R.find(entry)
        R.f.seek(e.offset)
        head = R.f.read(0x830)
        if len(head) < 0x830:
            continue
        rate = struct.unpack_from("<I", head, 16)[0] or 48000
        source = head[0x18:0x118].split(b"\0")[0].decode("latin-1")
        i = source.lower().find("\\sounds\\")
        folder = source[i + 1:].rsplit("\\", 1)[0] if i >= 0 else ""
        samples = struct.unpack_from(">I", head, 0x800 + 0x24)[0]
        out[name] = {"folder": folder, "category": _category(folder), "seconds": round(samples / rate, 2),
                     "archive": arc}
    gd._clip_index = out
    if cache:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        json.dump({"stamp": stamp, "clips": out}, open(cache, "w", encoding="utf-8"))
    return out


# words a line's clips usually have in their names (the picker lists these first)
SUGGEST = {"BattleRoar": ("battle-roar", "battle_roar", "roar", "taunt", "wins", "adds"),
           "Spawn": ("battle-roar", "roar", "adds", "intro"),
           "Special": ("roar", "special", "wins", "battle-roar"),
           "Stunned": ("stun", "dizzy", "roar", "snarl"),
           "Jacked": ("jacked", "roar", "snarl"),
           "JackedHeavy": ("roar", "grunt", "battle-roar"),
           "Effort": ("grunt", "effort", "attack", "hitcrash", "swing"),
           "Snarl": ("snarl", "idle", "growl", "breath"),
           "GetHitGrunt": ("get-hit", "grunt", "hit", "pain", "hurt", "shot"),
           "BlockTaunt": ("block", "taunt"),
           "Death": ("death", "die", "dying"),
           "JackRoar": ("roar", "jack", "battle-roar")}


def game_stream(gd, name):
    """(stream path, .rsd size, channels, rate) of a game clip (size None: a localized dialogue clip). The stream path is the one whose hash names the
    .rsd: the source path from "\\sounds\\" on (sound1/2), or from the language folder on (english.rcf)."""
    arc, entry = clips(gd)[name]
    data = gd.read_archive(arc, entry)
    channels, _bits, rate = struct.unpack_from("<III", data, 8)
    source = data[0x18:0x118].split(b"\0")[0].decode("latin-1")
    want = entry.replace("/", "\\").rsplit("\\", 1)[-1][:-4].lower()
    parts = source[:-4].split("\\") if source.lower().endswith(".wav") else source.split("\\")
    for i in range(len(parts)):
        stream = "\\".join(parts[i:])
        if songs.stream_hash(stream) == want:
            if arc not in ("sound1.rcf", "sound2.rcf"):
                return stream, None, 0, 0           # localized (english.rcf): found in the language's archive
            return stream, len(data), channels, rate
    raise KeyError(f"no stream path found for {name}")


def wav(gd, clip, converter):
    """WAV bytes of a clip (preview)."""
    if isinstance(clip, dict):
        return base64.b64decode(clip["wav"])
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "clip.rsd"
        src.write_bytes(gd.read_archive(*clips(gd)[clip]))
        dst = Path(folder) / "clip.wav"
        songs.convert(str(src), str(dst), converter)
        return dst.read_bytes()


def pcm(data):
    """16-bit mono 48 kHz samples of a WAV (checked like check_wav)."""
    check_wav(data)
    with wave.open(io.BytesIO(data)) as w:
        rate = w.getframerate()
        values = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels()).mean(1)
    return np.interp(np.arange(0, len(values), rate / 48000), np.arange(len(values)), values).astype("<i2").tobytes()


def wav48(data):
    """The WAV as the stand-in stream declares it (overrides.txt: mono, 48 kHz, 16-bit)."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(songs.RATE)
        w.writeframes(pcm(data))
    return out.getvalue()


def check_wav(data):
    """Raises ValueError unless `data` is a 16-bit PCM WAV of up to 30 s. Returns its length in 48 kHz samples."""
    with wave.open(io.BytesIO(data)) as w:
        rate = w.getframerate()
        if w.getsampwidth() != 2 or w.getnframes() > rate * 30 or not w.getnframes():
            raise ValueError("Choose a 16-bit PCM WAV up to 30 seconds long.")
        return int(np.ceil(w.getnframes() * songs.RATE / rate))


# -- the bank ---------------------------------------------------------------------------------------------
def names(key):
    """(object name, dialogue group, sound name) of a custom titan identifier."""
    obj = key.lower()
    return obj, obj + "1", "obj:" + key


def _wav_stream(key, line, i):
    return f"{WAV_FOLDER}\\{key.lower()}_{line.lower()}_{i}"


def _streams(gd, key, line, clip_list):
    """[(stream, rsd size, channels, rate, standin or None, wav or None)]"""
    out = []
    for i, clip in enumerate(clip_list):
        if isinstance(clip, dict):
            data = base64.b64decode(clip["wav"])
            stream = _wav_stream(key, line, i)
            standin = songs.standin_rsd(stream, check_wav(data), channels=1)
            out.append((stream, len(standin), 1, songs.RATE, standin, wav48(data)))
        else:
            out.append((*game_stream(gd, clip), None, None))
    return out


def _template(bank):
    """Spike's dialogue chunk split: (header before the entry count, Snarl entry: before the LogicOr children,
    after them), plus the object chunk."""
    _head, chunks = music.load(bank)
    obj = next(c for c in chunks if c[0] == 0x1010007 and music.pstr("obj:Spike") in c[1])
    group = next(c for c in chunks if c[0] == music.SEQ and c[1].startswith(music.pstr("spike1")))
    data = group[1]
    start = data.index(music.pstr("Snarl")) - 0
    end = data.index(music.pstr("GetHitGrunt"))
    entry = data[start:end]
    first_entry = data.index(music.pstr("BattleRoar"))
    header = data[:first_entry - 4]                        # u32 entry count precedes the first entry
    lo = entry.index(b"SeqEventLogicOr\0") + 16 + 8        # id, float, then the u32 child count
    children = entry[lo + 4:]
    last = children.rindex(b"SeqEventStream\0")
    tail_start = children.index(b"\0", last + 15 + 4 + 4) + 1 + 18   # path NUL + 18 bytes of stream fields
    return header, entry[:lo], children[tail_start:], obj[1]


PITCH = (1.0, 1.0)     # Spike's lines randomize pitch 0.8..1.0 (deeper); custom clips play as recorded


def _entry(template, line, streams):
    before, after = template
    before = bytearray(music.pstr(line) + before[len(music.pstr("Snarl")):])
    i = before.index(b"SeqEventVarPitchRand\0") + 21 + 4          # event name, id, then min / max pitch
    struct.pack_into(">ff", before, i, *PITCH)
    before = bytes(before)
    kids = b""
    for n, (stream, size, channels, rate, _s, _w) in enumerate(streams):
        sid = (songs.sound_id(stream) ^ 0x5A5A5A5A) & 0xFFFFFFFF
        # sound1/2 clip: u8 0, size, format 6, channels, rate, 16 bits. Localized dialogue (Koala's, Tiny's
        # lines): u8 1, 0, 0xF8, zeros - the game opens it in the current language's archive.
        fields = (b"\0" + struct.pack(">IBIII", size, 6, channels, rate, 16) if size is not None else
                  b"\1" + struct.pack(">IBIII", 0, 0xF8, 0, 0, 0))
        kids += music.pstr("SeqEventStream") + struct.pack(">I", sid) + music.pstr(stream) + fields
    return before + struct.pack(">I", len(streams)) + kids + after


def build(gd, titans, repl):
    """Adds the voices of custom titans [(key, voice lines)]: bank chunks, map rules (Spike's sounds + the lines),
    WAV stand-in streams (new sound1.rcf entries). Returns [(stream, wav bytes)] for audio/overrides.txt."""
    bank = repl.get(BANK) or gd.read_archive(*BANK.split("::"))
    smap_key = "sound1.rcf::sound/zscripts/map.p3d"
    smap = repl.get(smap_key) or gd.read_archive(*smap_key.split("::"))
    head_bytes, before, after, _obj = _template(bank)
    head, _spike = music.load(bank)
    chunks = []
    sfx_groups = []
    audio = []
    prefix, rules, tail = soundmap.parse(smap)
    stun = "fightree:" + STUN_EVENT.decode()
    if not any(dict(r["pairs"]).get("event") == stun for r in rules):
        rules += [dict(r, pairs=[(k, stun if v == "fightree:vo_battleroar" else v) for k, v in r["pairs"]])
                  for r in list(rules) if ("event", "fightree:vo_battleroar") in r["pairs"]]
    for key, voice, *more in titans:
        sfx = more[0] if more else []
        obj, group, sound = names(key)
        if any(c[0] == 0x1010007 and music.pstr(sound) in c[1] for c in chunks):
            continue
        prefix, rules, tail = soundmap.parse(soundmap.alias(soundmap.dump(prefix, rules, tail), SOURCE, sound, SKIP))
        entries = []
        for line, _label, events in LINES:
            streams = _streams(gd, key, line, voice.get(line) or [])
            if not streams:
                continue
            entries.append(_entry((before, after), line, streams))
            audio += [(s[0], s[5]) for s in streams if s[4] is not None]
            for stream, *_rest, standin, _w in streams:
                if standin is not None:
                    repl["sound1.rcf::" + songs.rsd_entry(stream).replace("\\", "/")] = standin
            for event in events:
                priority, chance, flag = PARAMS[event]
                params = struct.pack(">IfB", priority, chance, flag) + music.pstr(sound) + music.pstr(line)
                rules.append(dict(pairs=[("actor", sound), ("event", event)], action="PlayDialogue", params=params))
        # Sound keys on the attack timelines (titansfx): a game effect layer, or a clip / WAV as a layer of the
        # titan's own SFX group (instant, unlike a dialogue line); a localized dialogue clip stays a line.
        from . import titansfx
        own_layers = []
        for event, chosen in sfx:
            if "layer" in chosen:
                rules.append(titansfx.layer_rule(sound, event, *chosen["layer"]))
                continue
            line = titansfx.line(event)
            clip = chosen["clip"] if "clip" in chosen else dict(name=chosen.get("name", "sound.wav"), wav=chosen["wav"])
            streams = _streams(gd, key, line, [clip])
            audio += [(s[0], s[5]) for s in streams if s[4] is not None]
            for stream, *_rest, standin, _w in streams:
                if standin is not None:
                    repl["sound1.rcf::" + songs.rsd_entry(stream).replace("\\", "/")] = standin
            stream, size, channels, rate, _s, _w = streams[0]
            if size is None:
                entries.append(_entry((before, after), line, streams))
                rules.append(titansfx.dialogue_rule(sound, event))
            else:
                own_layers.append((line, (stream, size, channels, rate)))
                rules.append(titansfx.layer_rule(sound, event, titansfx.group_name(key), line))
        if own_layers:
            common = gd.read_archive("sound1.rcf", titansfx.COMMON)
            sfx_group = [music.SEQ, titansfx.group(common, key, own_layers), b""]
        else:
            sfx_group = None
        chunks.append([0x1010007, music.pstr(obj) + music.pstr(obj) + music.pstr(sound), b""])
        if entries:
            name_end = len(music.pstr("spike1"))
            data = music.pstr(group) + head_bytes[name_end:] + struct.pack(">I", len(entries)) + b"".join(entries)
            chunks.append([music.SEQ, data, b""])
        if sfx_group:
            # In Spike's own bank next to his "spike" SFX group: vocal.p3d loads as a dialogue bank, and an SFX
            # group there crashed the level load (2026-12-20).
            sfx_groups.append(sfx_group)
    if chunks:
        repl[VOICE_BANK] = music.dump(head, chunks)
    if sfx_groups:
        spike_head, spike_chunks = music.load(bank)
        repl[BANK] = music.dump(spike_head, spike_chunks + sfx_groups)
    repl[smap_key] = soundmap.dump(prefix, rules, tail)
    return audio


def overrides(audio):
    """[(file name, overrides.txt line)] for WAV clips."""
    out = []
    for stream, data in audio:
        name = stream.rsplit("\\", 1)[-1] + ".wav"
        sid = songs.sound_id(stream)
        out.append((name, f"{sid:08x}\t{name}\tsound1.rcf/{songs.rsd_entry(stream)}\t1\t{songs.RATE}"))
    return out
