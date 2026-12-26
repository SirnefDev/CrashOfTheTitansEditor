"""The custom levels' chapter select: a copy of the game's own episode screen (HUB), opened with X on it.

The runtime side (tools/de_runtime/cott/custom_levels.*) moves the HUB's episode index to 20 + k for custom level k
and keeps it there; this module puts what the game's own code shows for those indices into the game's own data,
made from the player's files on the player's machine:

  fighttrees/Frontend.bfig   HUBScreen's episode bar (Level_Timeline): an item per custom level (column 20 + k, text
                             key Episode_<level> = the level's "line above it", unlock id <level>); and one doll
                             block for all of them, a copy of episode 1's (L1_E1) with its first two dolls only,
                             CRASH'S STATS and LEVEL COMPLETE (REPLAY CHAPTER), appended after the tree's last record
                             so no record index moves. The game links records by their parent field (HUBScreen's),
                             and HUBScreen's child count must count it (else the game hangs at boot). Only the first
                             record past the original tree gets its dolls drawn (verified in game, 2026-11-30), so
                             the levels share it; the runtime picks it (its record index goes in custom_levels.txt)
                             and sets the REPLAY doll's tier per level.
  package/cdd70a8c.p3d       the frontend page GameStart_HUB.pag: EpisodeArt (the round picture) gets frames
                             FE_HUB_Episode_21.tga, ... = the levels' pictures (circle-masked, 128 x 128).
  package/d6aea592.p3d,      Fe_Frontend and the wood cone doll's package: the texture c_voodooFE_cone_purple.tga,
  package/6defcbd3.p3d       the wood doll recoloured purple with green gem eyes (a custom level never completed).
  FRONTEND_BIBLES            the header text Episode_<level> in the "frontend" text bibles.
"""
import struct

from . import bfig, geom, p3d, roombuild, textbible

FRONTEND_BFIG = "fighttrees/Frontend.bfig"
FE_PAGES = "package/cdd70a8c.p3d"           # Fe_Frontend_fe: the frontend pages and their sprites
FE_FRONTEND = "package/d6aea592.p3d"        # Fe_Frontend: the voodoo dolls' models and textures
WOOD = "package/6defcbd3.p3d"               # c_voodooFE_cone_wood
WOOD_TEXTURE = "c_voodooFE_cone_wood.tga"
PURPLE_TEXTURE = "c_voodooFE_cone_purple.tga"
STORY_EPISODES = 20
TEMPLATE_BLOCK = "L1_E1"
CUSTOM_BLOCK = "CustomLevels"
DOLLS_KEPT = 2                              # CRASH'S STATS, LEVEL COMPLETE
ITEM = 0x78C5BCD7                           # an Unlockables / timeline grid item (animation event)
ANIM = 0x27DE7629
SPRITE, PAGE, PAGE_IMAGE = 0x19005, 0x18002, 0x18022
PICTURE_SIZE = 128
# the packages with a "frontend" text bible (the episode screen's header reads Episode_<level> from it)
# the X hint (top left of the episode screen): copies of the screen's own EXIT GAME button and text; the runtime
# switches the text between the two keys
X_BUTTON, X_TEXT = "CottXButton", "CottXText"
X_GLYPH = "FE_Button_Image_Evade_Xenon"     # the X button's glyph (A Accept, B Back, Y Cheer)
TEXT_CUSTOM, TEXT_STORY = "Cott_HUB_Custom_Levels", "Cott_HUB_Story_Levels"
# on the custom levels' screen the runtime also shows B as BACK (the game's FE_Button_Back_Text) and Y as this:
TEXT_RANDOM = "Cott_HUB_Random_Level"
HINT_TEXTS = {TEXT_CUSTOM: "CUSTOM LEVELS", TEXT_STORY: "STORY LEVELS", TEXT_RANDOM: "RANDOM LEVEL",
              "Cott_HUB_Not_Completed": "NOT COMPLETED"}      # the purple REPLAY doll's status line
# the bottom row (page units, 640 x 480): B EXIT GAME moves left, RANDOM REPLAY / CONTINUE STORY Y right, and
# X CUSTOM LEVELS / STORY LEVELS goes in the middle at their height
EXIT_DX, CONTINUE_DX, HINT_X = -38, 30, 180
PERSISTENT_BIBLES = ["package/cdd70a8c.p3d", "package/c1e387c7.p3d", "package/1725c617.p3d", "package/79290aaa.p3d",
                     "package/b4c85fe7.p3d"]
FRONTEND_BIBLES = ["package/cdd70a8c.p3d", "package/b9c6f232.p3d", "package/ad83ca09.p3d", "package/7efdcd91.p3d",
                   "package/aabeaa37.p3d"]


# -- Frontend.bfig ------------------------------------------------------------------------------------------------
def _str(s):
    b = s.encode("latin-1")
    return struct.pack(">I", len(b)) + b + b"\0" * ((-len(b)) % 4)


def _read_str(b, o):
    n = struct.unpack_from(">I", b, o)[0]
    return b[o + 4:o + 4 + n].decode("latin-1"), o + 4 + n + (-n) % 4


def _anim(data, rec):
    """(offset of the ANIM section, its payload)."""
    for t, a, b in rec.sections:
        if t == ANIM:
            size = struct.unpack_from(">I", data, a + 4)[0]
            return a, data[a + 8:a + 8 + size]
    raise ValueError(f"{rec.name}: no animation section")


def _items(payload):
    """Start offsets of the grid items in an animation payload, plus its end."""
    starts, i = [], payload.find(struct.pack(">I", ITEM))
    while i >= 0:
        starts.append(i)
        i = payload.find(struct.pack(">I", ITEM), i + 4)
    return starts


def _with_anim(data, rec, payload):
    a, old = _anim(data, rec)
    return data[:a + 4] + struct.pack(">I", len(payload)) + payload + data[a + 8 + len(old):]


def timeline_item(template, column, key, unlock, number):
    """A Level_Timeline item like `template` (an episode's): its column, text key, unlock id and episode number."""
    o = 4
    grid, o = _read_str(template, o)
    row = template[o:o + 4]
    o += 8
    locked, o = _read_str(template, o)
    unlocked, o = _read_str(template, o)
    page, o = _read_str(template, o)
    desc, o = _read_str(template, o)
    _k1, o = _read_str(template, o)
    _k2, o = _read_str(template, o)
    flag = template[o:o + 4]
    o += 4
    _unlock, o = _read_str(template, o)
    m1 = template[o:o + 4]
    o += 8
    tail = template[o:]
    return (struct.pack(">I", ITEM) + _str(grid) + row + struct.pack(">I", column) + _str(locked) + _str(unlocked)
            + _str(page) + _str(desc) + _str(key) + _str(key) + flag + _str(unlock) + m1 + struct.pack(">I", number)
            + tail)


def patch_frontend_bfig(data, levels):
    """Timeline items and doll blocks for `levels` (level ids). Returns (data, [doll block record per level])."""
    root = bfig.parse(data)
    recs = list(root.walk())
    hub = next(r for r in recs if r.name == "HUBScreen")
    _a, payload = _anim(data, hub)
    starts = _items(payload)
    if len(starts) != STORY_EPISODES:
        raise ValueError(f"HUBScreen has {len(starts)} timeline items, not {STORY_EPISODES}: unknown Frontend.bfig")
    stride = starts[-1] - starts[-2]
    last = payload[starts[-1]:starts[-1] + stride]
    new = b"".join(timeline_item(last, STORY_EPISODES + k, f"Episode_{lv}", lv, STORY_EPISODES + 1 + k)
                   for k, lv in enumerate(levels))
    end = starts[-1] + stride
    data = _with_anim(data, hub, payload[:end] + new + payload[end:])

    # the doll blocks: episode 1's, two dolls
    root = bfig.parse(data)
    recs = list(root.walk())
    hub = next(r for r in recs if r.name == "HUBScreen")
    src = next(r for r in hub.children if r.name == TEMPLATE_BLOCK and r.type == bfig.BLOCK)
    _a, payload = _anim(data, src)
    starts = _items(payload)
    if len(starts) < DOLLS_KEPT:
        raise ValueError(f"{TEMPLATE_BLOCK}: {len(starts)} dolls")
    head = payload[:starts[0]]
    dolls = payload[starts[0]:starts[DOLLS_KEPT]] if len(starts) > DOLLS_KEPT else payload[starts[0]:]
    body = bytearray(data[src.header_end:src.body_end])
    a_rel = _anim(data, src)[0] - src.header_end
    old_size = struct.unpack_from(">I", body, a_rel + 4)[0]
    new_payload = head + dolls
    body[a_rel + 4:a_rel + 8 + old_size] = struct.pack(">I", len(new_payload)) + new_payload
    out = bytearray(data)
    first = len(recs) + 1
    # one block for all the custom levels (they show the same two dolls; the runtime sets the REPLAY doll's tier):
    # only the first record past the original tree gets its dolls drawn by the game. Its parent is HUBScreen (the
    # game links records by that field and walks parents), and HUBScreen's child count includes it.
    out += bfig._header(src, CUSTOM_BLOCK, recs.index(hub) + 1, 0) + body
    blocks = [first] * len(levels)
    bfig.set_child_count(out, hub, len(hub.children) + 1)
    out = bytes(out)
    return out, blocks


# -- the frontend page: EpisodeArt's frames -----------------------------------------------------------------------
def picture_png(image_bytes, size=PICTURE_SIZE):
    """The level's picture as the HUB shows it: the centre square, size x size, outside the circle transparent."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QImage, QPainter, QPainterPath
    img = QImage.fromData(image_bytes)
    if img.isNull():
        raise ValueError("can't read the picture")
    side = min(img.width(), img.height())
    img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side).scaled(
        size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = QImage(size, size, QImage.Format_ARGB32)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    p.setClipPath(path)
    p.drawImage(0, 0, img)
    p.end()
    buf = QByteArray()
    dev = QBuffer(buf)
    dev.open(QIODevice.WriteOnly)
    out.save(dev, "PNG")
    return bytes(buf.data())


def _sprite(template, name, png, size=PICTURE_SIZE):
    """A sprite like `template` (FE_HUB_Episode_20.tga) named `name` with one 32-bit PNG image."""
    _old, o = p3d.read_pstr(template.data, 0)
    image = p3d.Chunk(roombuild.IMAGE, p3d.pack_pstr(name) + struct.pack("<7I", 14000, size, size, 32, 0, 1, 1),
                      [p3d.Chunk(roombuild.IMAGEDATA, struct.pack("<I", len(png)) + png)])
    return p3d.Chunk(SPRITE, p3d.pack_pstr(name) + template.data[o:], [image])


def _find_page_image(chunk, page, name):
    for c in chunk.children:
        if c.id == PAGE and p3d.read_pstr(c.data, 0)[0] == page:
            for layer in c.children:
                for k in layer.children:
                    if k.id == PAGE_IMAGE and p3d.read_pstr(k.data, 0)[0] == name:
                        return k
        r = _find_page_image(c, page, name)
        if r is not None:
            return r
    return None


def _hint_element(template, name, key, dx, dy):
    """A copy of a text element (name, u32 0x12, x, y, w, h, ...) renamed, moved by (dx, dy), showing persistent/key."""
    _n, o = p3d.read_pstr(template.data, 0)
    body = bytearray(template.data[o:])
    x, y, w, h = struct.unpack_from("<4I", body, 4)
    struct.pack_into("<4I", body, 4, x + dx, y + dy, max(w, 200) if name == X_TEXT else w, h)
    ref = p3d.Chunk(template.children[0].id, p3d.pack_pstr("persistent") + p3d.pack_pstr(key))
    return p3d.Chunk(template.id, p3d.pack_pstr(name) + bytes(body), [ref])


def _move(element, dx):
    _n, o = p3d.read_pstr(element.data, 0)
    body = bytearray(element.data)
    x = struct.unpack_from("<I", body, o + 4)[0]
    struct.pack_into("<I", body, o + 4, x + dx)
    element.data = bytes(body)


def add_x_hint(layer):
    """X CUSTOM LEVELS in the middle of the bottom row (copies of ExitGameButton / ExitGameText), with EXIT GAME
    and RANDOM REPLAY moved out to make room."""
    byname = {p3d.read_pstr(k.data, 0)[0]: k for k in layer.children}
    if X_TEXT in byname:
        return
    button, text = byname["ExitGameButton"], byname["ExitGameText"]
    bx = struct.unpack_from("<I", button.data, p3d.read_pstr(button.data, 0)[1] + 4)[0]
    dx = HINT_X - bx
    hint = [_hint_element(button, X_BUTTON, X_GLYPH, dx, 0), _hint_element(text, X_TEXT, TEXT_CUSTOM, dx, 0)]
    for name in ("ExitGameButton", "ExitGameText"):
        _move(byname[name], EXIT_DX)
    for name in ("ContinueStoryButton", "ContinueStoryText"):
        _move(byname[name], CONTINUE_DX)
    layer.children += hint


def _find_page(chunk, page):
    for c in chunk.children:
        if c.id == PAGE and p3d.read_pstr(c.data, 0)[0] == page:
            return c
        r = _find_page(c, page)
        if r is not None:
            return r
    return None


def patch_frontend_pages(data, pictures):
    """EpisodeArt frames 21.. (FE_HUB_Episode_21.tga, ...) with `pictures` (PNG bytes per custom level)."""
    root = p3d.load(data)
    art = _find_page_image(root, "GameStart_HUB.pag", "EpisodeArt")
    if art is None:
        raise ValueError("no EpisodeArt in GameStart_HUB.pag")
    d = art.data
    first = b"FE_HUB_Episode_01.tga"
    i = d.find(first)
    count_at = i - 1 - 4                                  # u32 count, then the frames as pstrs
    count = struct.unpack_from("<I", d, count_at)[0]
    if count != STORY_EPISODES:
        raise ValueError(f"EpisodeArt has {count} frames, not {STORY_EPISODES}")
    names = [f"FE_HUB_Episode_{STORY_EPISODES + 1 + k:02d}.tga" for k in range(len(pictures))]
    add_x_hint(_find_page(root, "GameStart_HUB.pag").children[0])
    art.data = (d[:count_at] + struct.pack("<I", count + len(names)) + d[count_at + 4:]
                + b"".join(p3d.pack_pstr(n) for n in names))
    kids = root.children
    at = next(j for j, c in enumerate(kids) if c.id == SPRITE and p3d.read_pstr(c.data, 0)[0] == "FE_HUB_Episode_20.tga")
    template = kids[at]
    kids[at + 1:at + 1] = [_sprite(template, n, png) for n, png in zip(names, pictures)]
    return p3d.dump(root)


# -- the purple doll ----------------------------------------------------------------------------------------------
WOOD_BASE, GEM_BASE = (128, 58, 168), (60, 215, 95)     # purple wood, green gem eyes


def _purple_rgb(rgb, wood_mean, gem_mean):
    """(N, 3) float colours -> recoloured: wood tones purple, the blue-grey gem green, keeping the shading."""
    import numpy as np
    lum = rgb @ np.array([0.30, 0.59, 0.11], np.float32)
    gem = (rgb[:, 2] > rgb[:, 0] + 12) & (rgb[:, 2] > rgb[:, 1])
    k = np.where(gem, lum / gem_mean, lum / wood_mean)[:, None]
    base = np.where(gem[:, None], np.array(GEM_BASE, np.float32), np.array(WOOD_BASE, np.float32))
    return np.clip(base * k, 0, 255)


def purple_texture(wood_package):
    """The wood cone doll's texture recoloured: the wood purple, its (blue-grey) gem eyes green. The wood's own
    compressed DDS with each block's two colour endpoints recoloured, so the format and the alpha (a gloss mask the
    doll's shader reads) stay exactly the game's."""
    import numpy as np
    root = p3d.load(wood_package)
    c = next(c for c in root.children if c.id == geom.TEXTURE and p3d.read_pstr(c.data, 0)[0] == WOOD_TEXTURE)
    _n, img = geom.decode_texture(c)
    _k, w, h, raw = img
    f = np.frombuffer(raw, np.uint8).reshape(-1, 4)[:, :3].astype(np.float32)
    lum = f @ np.array([0.30, 0.59, 0.11], np.float32)
    gem = (f[:, 2] > f[:, 0] + 12) & (f[:, 2] > f[:, 1])
    wood_mean = max(1.0, float(lum[~gem].mean())) if (~gem).any() else 128.0
    gem_mean = max(1.0, float(lum[gem].mean())) if gem.any() else 128.0

    def recolour(dds):
        four = dds[84:88]
        bs = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16}[four]
        n = (len(dds) - 128) // bs
        blocks = np.frombuffer(dds, np.uint8, n * bs, 128).reshape(n, bs).copy()
        col = blocks[:, bs - 8:]
        c0 = col[:, 0].astype(np.uint16) | (col[:, 1].astype(np.uint16) << 8)
        c1 = col[:, 2].astype(np.uint16) | (col[:, 3].astype(np.uint16) << 8)

        def unpack(c):
            return np.stack([((c >> 11) & 31) * 255 / 31, ((c >> 5) & 63) * 255 / 63, (c & 31) * 255 / 31], 1).astype(np.float32)

        def pack(rgb):
            r = np.round(rgb[:, 0] * 31 / 255).astype(np.uint16)
            g = np.round(rgb[:, 1] * 63 / 255).astype(np.uint16)
            b = np.round(rgb[:, 2] * 31 / 255).astype(np.uint16)
            return (r << 11) | (g << 5) | b

        four_colour = c0 > c1                          # DXT1's 3-colour blocks keep their order rule
        n0 = pack(_purple_rgb(unpack(c0), wood_mean, gem_mean))
        n1 = pack(_purple_rgb(unpack(c1), wood_mean, gem_mean))
        idx = col[:, 4:8].copy().view("<u4")[:, 0]
        swap = (four_colour & (n0 < n1)) | (~four_colour & (n0 > n1))
        n0, n1 = np.where(swap, n1, n0), np.where(swap, n0, n1)
        # indices: 0 <-> 1 always; in 4-colour blocks also 2 <-> 3 (the two in-between colours swap sides)
        flip = np.where(four_colour, 0xFFFFFFFF, 0x55555555).astype(np.uint32)
        three = ~four_colour
        if three.any():                                 # 3-colour blocks: only 0 <-> 1 (2 = middle, 3 = transparent)
            hi = (idx >> 1) & 0x55555555
            flip = np.where(three, (~hi & 0x55555555).astype(np.uint32), flip)
        idx = np.where(swap, idx ^ flip, idx).astype(np.uint32)
        col[:, 0], col[:, 1] = n0 & 255, n0 >> 8
        col[:, 2], col[:, 3] = n1 & 255, n1 >> 8
        col[:, 4:8] = idx.astype("<u4").view(np.uint8).reshape(-1, 4)
        blocks[:, bs - 8:] = col
        return dds[:128] + blocks.tobytes() + dds[128 + n * bs:]

    kids = []
    for image in c.children:
        if image.id != geom.IMAGE:
            kids.append(image)
            continue
        _old, o = p3d.read_pstr(image.data, 0)
        sub = []
        for d in image.children:
            if d.id == geom.IMAGEDATA and d.data[4:8] == b"DDS ":
                size = struct.unpack_from("<I", d.data, 0)[0]
                dds = recolour(d.data[4:4 + size])
                d = p3d.Chunk(d.id, struct.pack("<I", len(dds)) + dds + d.data[4 + size:], d.children)
            sub.append(d)
        kids.append(p3d.Chunk(image.id, p3d.pack_pstr(PURPLE_TEXTURE) + image.data[o:], sub))
    _old, o = p3d.read_pstr(c.data, 0)
    return p3d.Chunk(c.id, p3d.pack_pstr(PURPLE_TEXTURE) + c.data[o:], kids)


def add_texture(package, tex):
    root = p3d.load(package)
    root.children = [c for c in root.children
                     if not (c.id == geom.TEXTURE and p3d.read_pstr(c.data, 0)[0] == PURPLE_TEXTURE)]
    root.children.append(tex)
    return p3d.dump(root)


# -- everything ---------------------------------------------------------------------------------------------------
def build(read, levels):
    """read(path) -> the current bytes of an archive file. levels: [{"level", "top_line" (the header), "picture" (image bytes or None),
    "minions", "spybots", "combo"}]. Returns ({path: new bytes}, custom_levels.txt text for the runtime)."""
    if not levels:
        return {}, ""
    ids = [lv["level"] for lv in levels]
    bfig_data, blocks = patch_frontend_bfig(read(FRONTEND_BFIG), ids)
    default = None
    pictures = []
    for lv in levels:
        png = None
        if lv.get("picture"):
            try:
                png = picture_png(lv["picture"])
            except ValueError:
                png = None
        if png is None:
            if default is None:
                default = picture_png(_default_picture(read(FE_PAGES)))
            png = default
        pictures.append(png)
    out = {FRONTEND_BFIG: bfig_data, FE_PAGES: patch_frontend_pages(read(FE_PAGES), pictures)}
    tex = purple_texture(read(WOOD))
    out[WOOD] = add_texture(read(WOOD), tex)
    out[FE_FRONTEND] = add_texture(read(FE_FRONTEND), tex)
    texts = {f"Episode_{lv['level']}": lv.get("top_line") or "CUSTOM LEVEL" for lv in levels}
    for path in FRONTEND_BIBLES:
        out[path] = textbible.set_strings(out.get(path) or read(path), texts)
    for path in PERSISTENT_BIBLES:
        out[path] = textbible.set_strings(out.get(path) or read(path), HINT_TEXTS)
    lines = ["# custom levels in the episode screen's copy (X): level, doll block record, minions, spybots, combo"]
    for lv, block in zip(levels, blocks):
        lines.append("\t".join(str(x) for x in (lv["level"], block, lv.get("minions", 0), lv.get("spybots", 0),
                                                 lv.get("combo", 0))))
    return out, "\n".join(lines) + "\n"


def _default_picture(pages):
    """No picture chosen: episode 1's."""
    root = p3d.load(pages)
    for c in root.children:
        if c.id == SPRITE and p3d.read_pstr(c.data, 0)[0] == "FE_HUB_Episode_01.tga":
            data = c.children[0].children[0].data
            return data[4:4 + struct.unpack_from("<I", data, 0)[0]]
    raise ValueError("no FE_HUB_Episode_01.tga")
