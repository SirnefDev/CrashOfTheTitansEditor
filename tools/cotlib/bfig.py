"""Fight-tree files (fighttrees/*.bfig): structure parser.

Layout (big-endian), reverse-engineered 2026-11-26 (docs/RESEARCH.md section 16):

  "fig0", then one tree written depth-first. Every tree record is
      [u32 type][u32 name length][name, zero-padded to a multiple of 4][u32 depth][u32 child count]
      [type-specific body]
      [children: `child count` records of depth + 1]
  Record types with a body of sized sections (BODY_TYPES): the tree root, nodes and the "content blocks" that a
  node picks by name (species blocks such as "Spike", "StrongSpike", "CrashSpike"). Their body is a run of sections
  [u32 type][u32 size][payload] ending with the END section. A section with size 0 still has a fixed empty payload
  (EMPTY_PAYLOAD). Exits (EXIT) carry 6 more u32 fields (target node index among them) and then an END section.

Only sections carry byte sizes, so inserting a child record needs nothing but the parent's child count + 1.
"""
import struct

TREE = 0xE056B923
NODE = 0x83A93633
BLOCK = 0xE8CB721B          # content block chosen by sub-type name ("Spike")
BLOCK_JACKER = 0x831D1C2D   # e.g. "CrashSpike" (jacker + sub-type)
BLOCK_BANK = 0x602941B8     # e.g. "StrongSpike" (bank + sub-type)
EXIT = 0xBC27359D
SCRIPT = 0x04F3A980         # section: node script events
ANIM = 0x27DE7629           # section: animation + timed events (snippets, effects, sounds, attack volumes)
END = 0x0A870F46            # section: end of a record's body
EMPTY_PAYLOAD = {SCRIPT: 8, ANIM: 8, END: 12}

BODY_TYPES = {TREE, NODE, BLOCK, BLOCK_JACKER, BLOCK_BANK}
NAMES = {TREE: "tree", NODE: "node", BLOCK: "block", BLOCK_JACKER: "block_jacker", BLOCK_BANK: "block_bank",
         EXIT: "exit"}


class Record:
    __slots__ = ("type", "name", "depth", "start", "header_end", "body_end", "end", "children", "fields",
                 "sections", "parent")

    def kind(self):
        return NAMES.get(self.type, f"{self.type:08x}")

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def __repr__(self):
        return f"<{self.kind()} {self.name!r} depth {self.depth} @{self.start:#x}..{self.end:#x} {len(self.children)} children>"


def _u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


def _section(d, o):
    """(type, start, end). SCRIPT/ANIM: size bytes, or 8 when empty. END (the exit script): size + 4 bytes, or 12
    when empty (verified: every fight tree of the game parses to its exact length)."""
    t, size = struct.unpack_from(">II", d, o)
    if not size:
        return t, o, o + 8 + EMPTY_PAYLOAD.get(t, 0)
    return t, o, o + 8 + size + (4 if t == END else 0)


def _record(d, o, parent=None):
    r = Record()
    r.type = _u32(d, o)
    n = _u32(d, o + 4)
    if n > 256:
        raise ValueError(f"bad record name length {n} at {o:#x}")
    r.name = d[o + 8:o + 8 + n].decode("latin-1")
    p = o + 8 + n + (-n) % 4
    r.depth, count = struct.unpack_from(">II", d, p)
    p += 8
    r.start, r.header_end, r.parent, r.sections, r.fields = o, p, parent, [], ()
    # Other node-like / exit-like record types exist ("Jacking" 974d5bd1, "EnterGrappleBoss" e9d67f57): a body that
    # starts with a section is node-like, anything else is exit-like (6 fields + END).
    if r.type in BODY_TYPES or (r.type != EXIT and _u32(d, p) in EMPTY_PAYLOAD):
        while True:
            t, a, b = _section(d, p)
            if t not in EMPTY_PAYLOAD:
                raise ValueError(f"unknown section {t:08x} at {a:#x} in {r.name!r}")
            r.sections.append((t, a, b))
            p = b
            if t == END:
                break
    else:
        # 5 fields (the 5th is the target node index) + the target's path as a length-prefixed string: empty for
        # exits inside the bank, "/globalBank/Crash/Root/Jacking/..." for cross-bank exits (96afd251)
        r.fields = struct.unpack_from(">5I", d, p)
        n = _u32(d, p + 20)
        r.fields = r.fields + (d[p + 24:p + 24 + n].decode("latin-1"),)
        p += 24 + n + (-n) % 4
        t, a, b = _section(d, p)
        if t != END:
            raise ValueError(f"exit {r.name!r} at {o:#x}: no END section")
        r.sections.append((t, a, b))
        p = b
    r.body_end = p
    r.children = []
    for _ in range(count):
        c = _record(d, p, r)
        r.children.append(c)
        p = c.end
    r.end = p
    return r


def parse(data):
    """-> root Record. Raises ValueError when the file doesn't follow the layout above."""
    if data[:4] != b"fig0":
        raise ValueError("not a fight tree (no fig0)")
    root = _record(data, 4)
    if root.end != len(data):
        raise ValueError(f"parse ended at {root.end:#x} of {len(data):#x}")
    return root


def set_child_count(data, rec, count):
    """Rewrite rec's child count in a bytearray."""
    struct.pack_into(">I", data, rec.header_end - 4, count)


# -- writing --------------------------------------------------------------------------------------------------------
NO_TARGET = 0xFFFFFFFF


def _header(rec, name, parent_index, count):
    raw = name.encode("latin-1")
    return (struct.pack(">II", rec.type, len(raw)) + raw + b"\0" * ((-len(raw)) % 4) +
            struct.pack(">II", parent_index, count))


def rebuild(data, root, dup=None, rename=None):
    """Re-serialize the tree, optionally duplicating subtrees.

    dup(rec) -> True: a copy of rec's whole subtree is written right after it; inside the copy every record that
    dup() also accepts gets rename(its name) (so nested sub-type blocks follow). Indices are 1-based in tree order;
    every parent field and exit target is renumbered, and an exit inside a copy that targets a record of the copied
    subtree targets that record's copy. Without dup the output is byte-identical to the input."""
    out = []      # [record, name, copy key or None, parent slot, child count]

    def emit_tree(rec, copy, parent_slot):
        variants = [None]
        if copy is None and dup is not None and dup(rec):
            variants.append((id(rec), len(out)))
        for cp in variants if copy is None else [copy]:
            name = rename(rec.name) if (cp is not None and dup is not None and dup(rec)) else rec.name
            slot = len(out)
            entry = [rec, name, cp, parent_slot, 0]
            out.append(entry)
            n = len(out)
            for c in rec.children:
                emit_tree(c, cp, slot)
            entry[4] = sum(1 for e in out[n:] if e[3] == slot)

    emit_tree(root, None, None)
    old_index = {id(r): i + 1 for i, r in enumerate(root.walk())}
    new_of_orig, new_of_copy = {}, {}
    for i, (r, name, cp, ps, _n) in enumerate(out):
        if cp is None:
            new_of_orig[old_index[id(r)]] = i + 1
        else:
            new_of_copy[(cp, old_index[id(r)])] = i + 1
    buf = bytearray(b"fig0")
    for i, (r, name, cp, ps, count) in enumerate(out):
        buf += _header(r, name, 0 if ps is None else ps + 1, count)
        body = bytearray(data[r.header_end:r.body_end])
        if r.type not in BODY_TYPES:
            t = struct.unpack_from(">I", body, 16)[0]
            if t != NO_TARGET:
                nt = new_of_copy.get((cp, t)) if cp is not None else None
                struct.pack_into(">I", body, 16, nt or new_of_orig.get(t, t))
        buf += body
    return bytes(buf)


SUBTYPE_BLOCKS = (BLOCK, BLOCK_BANK, BLOCK_JACKER)


def subtype_block(rec, sub_type, bank):
    """Is rec a content block for sub-type `sub_type` ("Spike", "StrongSpike", "CrashSpike", "ContentSpike")?"""
    return (rec.type in SUBTYPE_BLOCKS and rec.name.endswith(sub_type) and
            rec.name[:-len(sub_type)] in ("", bank, "Crash", "Content"))


def add_subtype(data, sub_type, bank, new_sub_type):
    """Copy every content block of `sub_type` as a block of `new_sub_type` (same moves, its own copy).
    Returns (new data, number of blocks added)."""
    root = parse(data)
    n = sum(1 for r in root.walk() if subtype_block(r, sub_type, bank))
    if not n:
        return data, 0
    out = rebuild(data, root, lambda r: subtype_block(r, sub_type, bank),
                  lambda name: name[:-len(sub_type)] + new_sub_type)
    return out, n


def replace_snippet(data, rec_start, rec_end, old, new, at=None):
    """Replace the first Lua snippet with text `old` inside [rec_start, rec_end) (or the one whose text starts at
    offset `at`) by `new` (any length), fixing the size of the enclosing ANIM / SCRIPT section. Returns new bytes.
    The game crashes on snippets longer than about 480 bytes (its longest is 479; RESEARCH 32c)."""
    if len(new) > 479:
        raise ValueError(f"fight-tree snippet too long ({len(new)} bytes, at most 479)")
    d = bytearray(data)
    i = d.find(old, rec_start, rec_end) if at is None else (at if d[at:at + len(old)] == old else -1)
    if i < 0 or struct.unpack_from(">I", d, i - 4)[0] != len(old):
        raise ValueError(f"snippet {old[:40]!r} not found")
    # the enclosing section: the last SCRIPT/ANIM/END section header before i whose span covers i
    j = i
    while True:
        j = max(d.rfind(struct.pack(">I", t), rec_start, j) for t in (SCRIPT, ANIM, END))
        if j < 0:
            raise ValueError("no section around the snippet")
        if j % 4 == 0:
            t, a, b = _section(d, j)
            if a < i < b:
                break
    # snippet text is always followed by 1-4 zero bytes (an aligned length gets 4: every snippet of the game's trees
    # ends in a NUL; a snippet with none crashes the game when its titan spawns, verified 2026-12-02)
    pad_old, pad_new = 4 - len(old) % 4, 4 - len(new) % 4
    delta = len(new) + pad_new - len(old) - pad_old
    d[i - 4:i + len(old) + pad_old] = struct.pack(">I", len(new)) + new + b"\0" * pad_new
    struct.pack_into(">I", d, j + 4, struct.unpack_from(">I", d, j + 4)[0] + delta)
    return bytes(d)


def append_copy(data, src_index, keep=None, rename=None, via_exit=None, via_name=None):
    """Append a copy of record #src_index's subtree as a new last child of the top-level record, so every existing
    index stays valid (the compiled bank Lua is keyed by them). keep(rec) -> False drops a record with its subtree;
    rename(rec) -> new name or None. via_exit: index of an exit record to copy in front of it (its target becomes
    the copy, and the copy becomes its only child), like the original "exit -> node" pairs.
    Returns (new data, {old index: new index} of the copied records, index of the first appended record)."""
    root = parse(data)
    recs = list(root.walk())
    index = {id(r): i + 1 for i, r in enumerate(recs)}
    nxt = len(recs) + 1
    plan = []                      # (record, name, parent index, child count, new index, retarget)

    def take(rec, parent_index):
        nonlocal nxt
        me = nxt
        nxt += 1
        entry = [rec, (rename(rec) if rename else None) or rec.name, parent_index, 0, me, None]
        plan.append(entry)
        kids = [c for c in rec.children if keep is None or keep(c)]
        entry[3] = len(kids)
        for c in kids:
            take(c, me)
        return me

    first = nxt
    if via_exit is not None:
        ex = recs[via_exit - 1]
        plan.append([ex, via_name or ex.name, 1, 1, nxt, "src"])
        nxt += 1
        src_new = take(recs[src_index - 1], first)
    else:
        src_new = take(recs[src_index - 1], 1)
    mapping = {index[id(e[0])]: e[4] for e in plan if e[5] is None}
    buf = bytearray(data)
    for rec, name, parent_index, count, me, retarget in plan:
        buf += _header(rec, name, parent_index, count)
        body = bytearray(data[rec.header_end:rec.body_end])
        if rec.type not in BODY_TYPES:
            t = struct.unpack_from(">I", body, 16)[0]
            if retarget == "src":
                struct.pack_into(">I", body, 16, src_new)
            elif t != NO_TARGET and t in mapping:
                struct.pack_into(">I", body, 16, mapping[t])
        buf += body
    set_child_count(buf, root, len(root.children) + 1)
    return bytes(buf), mapping, first
