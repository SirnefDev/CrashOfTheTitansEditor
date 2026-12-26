"""Decode Pure3D geometry, shaders and textures for the editor's viewport.

Chunks used (ids verified on CotT 360 data; names from Pure3D / CrateModLoader's CTTR reader):
  0x00010000 Mesh            pstr name, u32 version, u32 nPrimGroups
  0x00010001 Skin            pstr name, u32 version, pstr skeleton, u32 nPrimGroups (drawn in bind pose)
  0x00010020 PrimitiveGroup  u32 version, pstr shader, u32 primType (0 tri list, 1 tri strip, 2 lines, 3 line strip),
                             u32 vertexType, u32 nVerts, u32 nIndices, u32 nMatrices, ...
  0x00010005 PositionList    u32 n, float3[n]
  0x00010006 NormalList      u32 n, float3[n]
  0x00010007 UVList          u32 n, u32 channel, float2[n]
  0x00010008 ColourList      u32 n, u32 argb[n]
  0x0001000A IndexList       u32 n, u32[n]
  0x00011000 Shader          pstr name, u32 version, pstr pddiShader, u32 translucent, ... children params:
  0x00011002 ShaderTexParam  char[4] param, pstr texture   (0x11003 int, 0x11004 float, 0x11005 colour)
  0x00019000 Texture         pstr name, u32 ver, w, h, bpp, alphaDepth, nMips, type, usage, priority
  0x00019001 Image           pstr name, u32 ver, w, h, bpp, palettized, hasAlpha, format (1 PNG, 2 TGA)
  0x00019002 ImageData       u32 len, bytes: PNG, or an uncompressed TGA (8-bit colour-mapped for character
                             skins, whose alternative palettes are 0x19006 {pstr name} + 0x19007 {256 x BGRA})
"""
import struct

from . import p3d

SKIN = 0x10001
MESH, PRIM, POS, NORM, UV, COL, IDX = 0x10000, 0x10020, 0x10005, 0x10006, 0x10007, 0x10008, 0x1000A
SHADER, SHADER_TEX, SHADER_INT, SHADER_FLOAT, SHADER_COL = 0x11000, 0x11002, 0x11003, 0x11004, 0x11005
TEXTURE, IMAGE, IMAGEDATA, PALETTE, PALETTE_DATA = 0x19000, 0x19001, 0x19002, 0x19006, 0x19007
SKELETON, SKEL_JOINT = 0x23000, 0x23001
COMPOSITE, COMPOSITE_PRIM = 0x123000, 0x123001


def _arr(data, off, n, fmt):
    return list(struct.unpack_from(f"<{n * len(fmt)}{fmt[0]}", data, off)) if n else []


def decode_shader(c):
    name, o = p3d.read_pstr(c.data, 0)
    pddi, o = p3d.read_pstr(c.data, o + 4)
    translucent = struct.unpack_from("<I", c.data, o)[0]
    sh = {"name": name, "pddi": pddi, "translucent": bool(translucent), "params": {}}
    for ch in c.children:
        key = ch.data[:4].split(b"\0")[0].decode("latin-1")
        if ch.id == SHADER_TEX:
            sh["texture"] = p3d.read_pstr(ch.data, 4)[0]
            sh["params"][key] = sh["texture"]
        elif ch.id == SHADER_INT:
            sh["params"][key] = struct.unpack_from("<i", ch.data, 4)[0]
        elif ch.id == SHADER_FLOAT:
            sh["params"][key] = struct.unpack_from("<f", ch.data, 4)[0]
        elif ch.id == SHADER_COL:
            sh["params"][key] = struct.unpack_from("<I", ch.data, 4)[0]
    return sh


def decode_tga(raw, palette=None):
    """Uncompressed colour-mapped (type 1) or truecolour (type 2) TGA -> (w, h, RGBA top-down).
    `palette` (1024 bytes BGRA) replaces the embedded colour map, e.g. a skin's jacked palette."""
    idlen, cmtype, itype = raw[0], raw[1], raw[2]
    cm_first, cm_len, cm_bits = struct.unpack_from("<HHB", raw, 3)
    w, h, bpp, desc = struct.unpack_from("<HHBB", raw, 12)
    off = 18 + idlen
    pal = None
    if cmtype == 1:
        n = cm_len * (cm_bits // 8)
        pal = raw[off:off + n]
        off += n
    if palette is not None:
        pal, cm_len, cm_bits, cm_first = palette, len(palette) // 4, 32, 0
    if itype == 1 and pal is not None and cm_bits == 32:
        idx = raw[off:off + w * h]
        lut = [bytes((pal[i * 4 + 2], pal[i * 4 + 1], pal[i * 4], pal[i * 4 + 3])) for i in range(cm_len)]
        blank = bytes(4)
        px = b"".join(lut[i - cm_first] if 0 <= i - cm_first < cm_len else blank for i in idx)
    elif itype == 2 and bpp in (24, 32):
        step = bpp // 8
        src = raw[off:off + w * h * step]
        out = bytearray(w * h * 4)
        out[0::4], out[1::4], out[2::4] = src[2::step], src[1::step], src[0::step]
        out[3::4] = src[3::step] if step == 4 else bytes([255]) * (w * h)
        px = bytes(out)
    else:
        return None
    if not desc & 0x20:  # bottom-up -> top-down
        rows = [px[y * w * 4:(y + 1) * w * 4] for y in range(h)]
        px = b"".join(reversed(rows))
    return w, h, px


def decode_texture(c):
    """(name, image) for the largest mip: PNG bytes, or ("rgba", w, h, bytes) for TGA-backed images."""
    name, _ = p3d.read_pstr(c.data, 0)
    best = None
    for img in c.children:
        if img.id != IMAGE or not img.children:
            continue
        _n, o = p3d.read_pstr(img.data, 0)
        _v, w, h = struct.unpack_from("<3I", img.data, o)
        raw = img.children[0].data
        ln = struct.unpack_from("<I", raw, 0)[0]
        payload = raw[4:4 + ln]
        if not payload.startswith(b"\x89PNG"):
            t = decode_dds(payload) if payload[:4] == b"DDS " else decode_tga(payload)
            if t is None:
                continue
            payload = ("rgba",) + t
        if best is None or w * h > best[0]:
            best = (w * h, payload)
    return name, best[1] if best else None


def decode_prim(c):
    shader, o = p3d.read_pstr(c.data, 4)
    ptype, vtype, nv, ni = struct.unpack_from("<4I", c.data, o)
    pg = {"shader": shader, "type": ptype, "vtype": vtype}
    for ch in c.children:
        d = ch.data
        if ch.id == POS:
            n = struct.unpack_from("<I", d, 0)[0]
            pg["pos"] = _arr(d, 4, n, "fff")
        elif ch.id == NORM:
            n = struct.unpack_from("<I", d, 0)[0]
            pg["nrm"] = _arr(d, 4, n, "fff")
        elif ch.id == UV and "uv" not in pg:
            n, _chan = struct.unpack_from("<II", d, 0)
            pg["uv"] = _arr(d, 8, n, "ff")
        elif ch.id == COL:
            n = struct.unpack_from("<I", d, 0)[0]
            pg["col"] = _arr(d, 4, n, "I")
        elif ch.id == IDX:
            n = struct.unpack_from("<I", d, 0)[0]
            pg["idx"] = _arr(d, 4, n, "I")
    if "idx" not in pg and "pos" in pg:
        pg["idx"] = list(range(len(pg["pos"]) // 3))
    if ptype == 1:  # strip -> list
        s, out = pg["idx"], []
        for i in range(len(s) - 2):
            a, b, cc = s[i], s[i + 1], s[i + 2]
            if a == b or b == cc or a == cc:
                continue
            out += [a, b, cc] if i % 2 == 0 else [b, a, cc]
        pg["idx"] = out
        pg["type"] = 0
    return pg


def decode_package(data):
    """-> dict(meshes=[{name, prims, skin}], shaders={name: shader}, textures={name: image},
    palettes={name: 1024 bytes}, skeletons=[names])."""
    root = p3d.load(data)
    out = {"meshes": [], "shaders": {}, "textures": {}, "palettes": {}, "skeletons": []}
    for _d, c in root.walk():
        if c.id in (MESH, SKIN):
            name, _ = p3d.read_pstr(c.data, 0)
            prims = [decode_prim(ch) for ch in c.children if ch.id == PRIM]
            prims = [p for p in prims if p.get("pos") and p["type"] == 0]
            if prims:
                out["meshes"].append({"name": name, "prims": prims, "skin": c.id == SKIN})
        elif c.id == SHADER:
            sh = decode_shader(c)
            out["shaders"][sh["name"]] = sh
        elif c.id == TEXTURE:
            name, img = decode_texture(c)
            if img:
                out["textures"][name] = img
        elif c.id == PALETTE and c.children:
            out["palettes"][p3d.read_pstr(c.data, 0)[0]] = c.children[0].data
        elif c.id == SKELETON:
            out["skeletons"].append(p3d.read_pstr(c.data, 0)[0])
    return out


def decode_dds(dds):
    """DXT1 / DXT3 / DXT5 .dds (as the game's TGA-named textures hold) -> (w, h, RGBA bytes top-down), or None."""
    import numpy as np
    if dds[:4] != b"DDS ":
        return None
    h, w = struct.unpack_from("<II", dds, 12)
    four = dds[84:88]
    bs = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16}.get(four)
    if bs is None:
        return None
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    data = np.frombuffer(dds, np.uint8, bw * bh * bs, 128).reshape(bh * bw, bs)
    col = data[:, bs - 8:]
    c0 = col[:, 0].astype(np.uint32) | (col[:, 1].astype(np.uint32) << 8)
    c1 = col[:, 2].astype(np.uint32) | (col[:, 3].astype(np.uint32) << 8)

    def rgb(c):
        return np.stack([((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31], 1)
    p0, p1 = rgb(c0).astype(np.int32), rgb(c1).astype(np.int32)
    four_col = (c0 > c1) | (bs == 16)
    p2 = np.where(four_col[:, None], (2 * p0 + p1) // 3, (p0 + p1) // 2)
    p3 = np.where(four_col[:, None], (p0 + 2 * p1) // 3, 0)
    pal = np.stack([p0, p1, p2, p3], 1)                                  # (n, 4, 3)
    bits = col[:, 4:8].astype(np.uint32)
    idx = (bits[:, 0] | (bits[:, 1] << 8) | (bits[:, 2] << 16) | (bits[:, 3] << 24))
    sel = np.stack([(idx >> (2 * i)) & 3 for i in range(16)], 1)          # (n, 16)
    rgbpx = np.take_along_axis(pal, sel[:, :, None].repeat(3, 2), 1)      # (n, 16, 3)
    if bs == 8:
        a = np.where((~four_col[:, None]) & (sel == 3), 0, 255)
    elif four == b"DXT3":
        ab = data[:, :8]
        a = np.stack([((ab[:, i // 2] >> (4 * (i % 2))) & 15) * 17 for i in range(16)], 1)
    else:
        a0, a1 = data[:, 0].astype(np.int32), data[:, 1].astype(np.int32)
        ai = 0
        for k in range(6):
            ai = ai | (data[:, 2 + k].astype(np.uint64) << (8 * k))
        asel = np.stack([((ai >> np.uint64(3 * i)) & np.uint64(7)).astype(np.int32) for i in range(16)], 1)
        lut = np.zeros((len(a0), 8), np.int32)
        lut[:, 0], lut[:, 1] = a0, a1
        for k in range(2, 8):
            lut[:, k] = np.where(a0 > a1, ((8 - k) * a0 + (k - 1) * a1) // 7,
                                 np.where(k < 6, ((6 - k) * a0 + (k - 1) * a1) // 5, 0 if k == 6 else 255))
        a = np.take_along_axis(lut, asel, 1)
    px = np.concatenate([rgbpx, a[:, :, None]], 2).astype(np.uint8)        # (n, 16, 4)
    px = px.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)[:h, :w]
    return w, h, px.tobytes()
