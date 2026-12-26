"""sound/zscripts/map.p3d (sound1.rcf): the game's event -> sound rulebook (RESEARCH 34).

One chunk 0x1010005: pstr "default.Map", u32 1, u32 rule count, rules (nothing after the last).
(pstr = u32 length + bytes + NUL.) A rule is
    u32 n, n x (pstr key, pstr value)     conditions: actor / event / attacked / attacker / surface
    pstr action                           PlaySequenceLayer / PlayDialogue / MusicFade
    params                                action-specific (PlaySequenceLayer: pstr group, pstr layer, 5 bytes;
                                          PlayDialogue: 9 bytes, pstr speaker, pstr line, ...)
Conditions match an actor's m_SoundDialogueBehaviour.sound_name_text ("obj:Spike"). An actor whose name has no
rules plays none of its fight-tree sounds, hit impacts, footsteps or the blocked-punch clank.
"""
import struct

KEYS = {"actor", "event", "attacked", "attacker", "surface"}


def _pstr(d, o):
    n = struct.unpack_from(">I", d, o)[0]
    if n > 300 or o + 5 + n > len(d) or d[o + 4 + n] != 0:
        return None, o
    s = d[o + 4:o + 4 + n]
    if any(c < 32 or c > 126 for c in s):
        return None, o
    return s.decode(), o + 5 + n


def pstr(s):
    s = s.encode()
    return struct.pack(">I", len(s)) + s + b"\0"


def _head(d, o):
    """(pairs, action, params start) of a rule starting at o, or None."""
    if o + 4 > len(d):
        return None
    n = struct.unpack_from(">I", d, o)[0]
    if not 1 <= n <= 8:
        return None
    p, pairs = o + 4, []
    for _ in range(n):
        k, p = _pstr(d, p)
        if k not in KEYS:
            return None
        v, p2 = _pstr(d, p)
        if v is None:
            return None
        pairs.append((k, v))
        p = p2
    a, p2 = _pstr(d, p)
    if a is None or not a[:1].isupper():
        return None
    return pairs, a, p2


def parse(data):
    """-> (prefix bytes, [rule dict(pairs, action, params)], tail bytes)."""
    o = 24
    name, o = _pstr(data, o)
    if name != "default.Map":
        raise ValueError("not the sound map")
    count = struct.unpack_from(">I", data, o + 4)[0]
    o += 8
    prefix, rules = data[:o], []
    for i in range(count):
        head = _head(data, o)
        if not head:
            raise ValueError(f"sound map rule {i} at {o:#x} not understood")
        pairs, action, p = head
        q = p
        if i < count - 1:
            while not _head(data, q):
                q += 1
                if q >= len(data):
                    raise ValueError(f"sound map rule {i}: no next rule")
        else:
            q = len(data)
        rules.append(dict(pairs=pairs, action=action, params=data[p:q]))
        o = q
    return prefix, rules, data[o:]


def dump(prefix, rules, tail):
    body = bytearray(prefix)
    struct.pack_into(">I", body, len(prefix) - 4, len(rules))
    for r in rules:
        body += struct.pack(">I", len(r["pairs"]))
        for k, v in r["pairs"]:
            body += pstr(k) + pstr(v)
        body += pstr(r["action"]) + r["params"]
    body += tail
    # chunk header at 12: id, data size, total size (equal: no child chunks); file header: total size
    struct.pack_into(">II", body, 16, len(body) - 12, len(body) - 12)
    struct.pack_into(">I", body, 8, len(body))
    return bytes(body)


def layer(rule):
    """(group, layer) a PlaySequenceLayer rule plays, else None."""
    if rule["action"] != "PlaySequenceLayer":
        return None
    group, o = _pstr(rule["params"], 0)
    name, _o = _pstr(rule["params"], o)
    return group, name


def alias(data, source, name, skip=()):
    """Copy every rule naming `source` (actor / attacked / attacker) under `name` too, without the source's own
    dialogue (its voice) and without the (group, layer) sounds in `skip` (its roars and grunts), so `name` sounds
    like `source` in fights but keeps a voice of its own."""
    prefix, rules, tail = parse(data)
    if any(v == name for r in rules for _k, v in r["pairs"]):
        return data
    src = pstr(source)
    added = []
    for r in rules:
        if not any(v == source for _k, v in r["pairs"]):
            continue
        if layer(r) in skip:
            continue
        if src in r["params"]:
            if r["action"] == "PlayDialogue":
                continue                    # the source's own voice line
            raise ValueError(f"sound map rule {r['pairs']} names {source} in its action")
        added.append(dict(r, pairs=[(k, name if v == source else v) for k, v in r["pairs"]]))
    return dump(prefix, rules + added, tail)
