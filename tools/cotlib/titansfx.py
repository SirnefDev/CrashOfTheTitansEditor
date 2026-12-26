"""Sound keys on a custom titan's attack timelines (combo steps, Heavy, Special) - RESEARCH 42.

The game plays an attack's sounds from sound events in its fight-tree node (record 04c5d8ef: f32 frame, f32 -1,
string event, u32 0, u32 flag, u32 0). sound/zscripts/map.p3d turns "fightree:<event>" of the actor's sound name
into a sound. A custom titan's attack nodes get the timeline's Sound keys instead of Spike's own non-voice events
(customtitan._events); voice cues (vo_*, presentation_*) stay with the Sounds tab. Each key fires its own event
cottsfx_<n> with a rule of the titan's own (obj:<key>):

    {"layer": [group, layer]}   PlaySequenceLayer: a game sound effect of a bank that is always loaded with a
                                custom titan (char_common, char_spike, char_crash), with its own random variations
    {"clip": name}              a single game clip (any sound1/2 / english.rcf stream), played as a dialogue line
    {"wav": base64, "name": n}  an uploaded 16-bit WAV, a stand-in stream like the voices' (titanvoice)
"""
import re
import struct

from . import music, soundmap

BANKS = ("sound\\zscripts\\char_common.p3d", "sound\\zscripts\\char_spike.p3d", "sound\\zscripts\\char_crash.p3d")
# Layers that are voices, not effects (the Sounds tab plays the titan's own voice).
VOICE_LAYERS = {("spike", "presentation_roar"), ("spike", "spike_roar"), ("spike", "spike_get_hit_grunts"),
                ("spike", "spike_death_grunt")}
LAYER_TAIL = b"\0" * 5          # after PlaySequenceLayer's group and layer (every stock rule has zeros)
DIALOGUE = (15, 1.0, 1)         # PlayDialogue priority / probability / flag: always, like a battle cry
# Spike's own attack sounds (his jacked nodes 506 / 509 / 517 / 613), on his clips' frames: what a custom
# titan played before Sound keys existed. The special's donor (Grizzly's roar) has none a custom titan plays.
NATIVE = {
    "Swipe 1": (65, [(0, "big_attack_whoosh"), (10, "big_attack_whoosh")]),
    "Swipe 2": (93, [(0, "big_attack_whoosh"), (10, "big_attack_whoosh")]),
    "Swipe 3": (65, [(0, "big_attack_whoosh")]),
    "Heavy": (86, [(0, "big_attack_whoosh"), (15, "big_attack_whoosh"), (15, "sweetener")]),
}
EVENT_LAYERS = {"big_attack_whoosh": ("big_attack_whoosh", "big_attack_whoosh"), "sweetener": ("spike", "sweetener")}
VOICE_EVENT = re.compile(rb"^(vo_|presentation_)")
SPAN = 14                       # frames a migrated sound occupies on its row (about a whoosh)


def keys(cfg, action):
    return cfg.setdefault("sound_keys", {}).setdefault(action, [])


def migrate(cfg):
    """Put the sounds each attack already played on its timeline once (Spike's whooshes and sweetener)."""
    from . import actiontracks, customtitan as ct
    bank = cfg.setdefault("sound_keys", {})
    for i, action in enumerate(actiontracks.actions(cfg)):
        if action in bank:
            continue
        native = NATIVE.get(action) or (NATIVE["Swipe 3"] if action.startswith("Swipe ") else None)
        frames = ct.duration(cfg, action)
        rows = cfg.setdefault("timeline_rows", {}).get(action, 3)
        out = bank[action] = []
        ends = []                          # per new row: where its last sound ends (sounds never overlap)
        for frame, event in (native[1] if native else []):
            at = min(frames - 1, round(frame * frames / native[0]))
            lane = next((i for i, end in enumerate(ends) if end <= at), len(ends))
            if lane == len(ends):
                ends.append(0)
            ends[lane] = at + SPAN
            out.append(dict(mode="Sound", frame=at, row=rows + lane, sound=dict(layer=list(EVENT_LAYERS[event]))))
        if out:
            cfg["timeline_rows"][action] = rows + len(ends)


def label(sound):
    if "layer" in sound:
        group, layer = sound["layer"]
        return layer if layer == group else f"{group} · {layer}"
    if "clip" in sound:
        return sound["clip"]
    return sound.get("name", "WAV")


# -- the game's sound effects ---------------------------------------------------------------------------
def _layer_clips(data, names):
    """{layer: [clip names]} of one sound group: the clips between a layer's name and the next one's, plus those
    of the layers it plays (SeqEventPlayTrack)."""
    spots = sorted((m.start(), n) for n in names for m in re.finditer(re.escape(music.pstr(n)), data))
    own, plays = {}, {}
    for i, (at, name) in enumerate(spots):
        end = spots[i + 1][0] if i + 1 < len(spots) else len(data)
        part = data[at:end]
        own.setdefault(name, []).extend(c.decode("latin-1").rsplit("\\", 1)[-1]
                                        for c in re.findall(rb"sounds\\[\w\\\-]+", part))
    for name in names:
        plays[name] = list(own.get(name, []))
        if not plays[name]:
            # A layer that only plays other layers (big_attack_whoosh -> cutting / lethal whoosh).
            plays[name] = [c for other in names if other != name for c in own.get(other, [])]
    return plays


def layers(gd):
    """[(group, layer, [clip names])] of the game's sound effects a custom titan can play (cached on gd)."""
    if getattr(gd, "_titan_layers", None) is not None:
        return gd._titan_layers
    out = []
    for bank in BANKS:
        try:
            data = gd.read_archive("sound1.rcf", bank)
        except Exception:  # noqa: BLE001 - a missing bank just isn't offered
            continue
        if not data:
            continue
        _head, chunks = music.load(data)
        for cid, body, _kids in chunks:
            if cid != music.SEQ:
                continue
            group, kind, names = music.sequence_entries(body)
            if kind != "SFX" or not names:
                continue
            clips = _layer_clips(body, names)
            out += [(group, n, clips[n]) for n in names if (group, n) not in VOICE_LAYERS]
    gd._titan_layers = out
    return out


# -- export -----------------------------------------------------------------------------------------------
def plan(cfg):
    """({action: [(frame, event)]}, [(event, sound)]) for every Sound key, numbered in action order."""
    from . import actiontracks
    events, sounds = {}, []
    for action in actiontracks.actions(cfg):
        for k in sorted(cfg.get("sound_keys", {}).get(action, []), key=lambda k: k["frame"]):
            event = f"cottsfx_{len(sounds)}"
            sounds.append((event, k["sound"]))
            events.setdefault(action, []).append((float(k["frame"]), event))
    return events, sounds


def record(frame, event):
    """A fight-tree sound event (04c5d8ef)."""
    raw = event.encode("ascii")
    return (struct.pack(">Iff", 0x04C5D8EF, frame, -1.) + struct.pack(">I", len(raw)) + raw +
            b"\0" * (-len(raw) % 4) + struct.pack(">3I", 0, 1, 0))


def line(event):
    return "Sfx" + event.rsplit("_", 1)[-1]


def layer_rule(sound_name, event, group, layer):
    return dict(pairs=[("actor", sound_name), ("event", "fightree:" + event)], action="PlaySequenceLayer",
                params=soundmap.pstr(group) + soundmap.pstr(layer) + LAYER_TAIL)


def dialogue_rule(sound_name, event):
    params = struct.pack(">IfB", *DIALOGUE) + music.pstr(sound_name) + music.pstr(line(event))
    return dict(pairs=[("actor", sound_name), ("event", "fightree:" + event)], action="PlayDialogue", params=params)


# -- clips and WAVs as sound effects -----------------------------------------------------------------------
# Played as dialogue lines they started 0.8 - 1.15 s late (measured in game 2026-12-20, RESEARCH 42), so each
# titan gets an SFX group of its own in vocal.p3d, built like the game's "impacts" group: one layer per key with
# one SeqEventClip (u32 id, u8 0, path, then the voices' SeqEventStream fields: u8 0, u32 .rsd size, u8 6,
# channels, rate, 16).
COMMON = "sound\\zscripts\\char_common.p3d"


def group_name(key):
    return key.lower() + "_sfx"


def _template(common):
    """(group header before its entry count, entry before the clip count, entry after its clips) of impacts'
    bone_crushers layer (one clip)."""
    _head, chunks = music.load(common)
    data = next(c[1] for c in chunks if c[0] == music.SEQ and c[1].startswith(music.pstr("impacts")))
    header = data[:data.index(music.pstr("generic_punch")) - 4]
    entry = data[data.index(music.pstr("bone_crushers")):data.index(music.pstr("blocked_attack"))]
    lo = entry.index(b"SeqEventLogicOr\0") + 16 + 8
    children = entry[lo + 4:]
    last = children.rindex(b"SeqEventClip\0")
    at = last + 13 + 4 + 1                            # name, u32 id, u8 0, then the path's pstr
    tail = at + 4 + struct.unpack_from(">I", children, at)[0] + 1 + 18
    before = bytearray(entry[:lo])
    i = before.index(b"SeqEventVarPitchRand\0") + 21 + 4        # no random pitch: the sound as chosen
    struct.pack_into(">ff", before, i, 1.0, 1.0)
    return header, bytes(before), children[tail:]


def group(common, key, layers_):
    """The titan's SFX group chunk data: layers_ = [(layer name, (stream, rsd size, channels, rate))]."""
    from . import songs
    header, before, after = _template(common)
    header = music.pstr(group_name(key)) + header[len(music.pstr("impacts")):]
    entries = []
    for name, (stream, size, channels, rate) in layers_:
        head = music.pstr(name) + before[len(music.pstr("bone_crushers")):]
        sid = (songs.sound_id(stream) ^ 0x5A5A5A5A) & 0xFFFFFFFF
        # A clip event has a zero byte after its id that a stream event doesn't (one missing crashed the load).
        clip = (music.pstr("SeqEventClip") + struct.pack(">IB", sid, 0) + music.pstr(stream) +
                b"\0" + struct.pack(">IBIII", size, 6, channels, rate, 16))
        entries.append(head + struct.pack(">I", 1) + clip + after)
    return header + struct.pack(">I", len(entries)) + b"".join(entries)
