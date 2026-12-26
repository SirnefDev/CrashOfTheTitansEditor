"""Skyboxes: each level draws the drawable "skybox" from its own levels/<L>/Skybox.p3d (streamgraph
SetSkyboxDrawableName('skybox'); a few rooms use a second one, 'skybox_02', from the same file).

A level's Skybox.p3d is self-contained: textures, shaders, meshes, the composite drawable "skybox" (0x23000) and
its skeleton (0x123000), which name the meshes. So a custom level can take any level's sky by copying its file,
and a custom sky is L4_E3's (one texture, one shader "skybox_nina_pure3dSimpleShader", one sphere mesh
"pSphere1Shape" of radius 214) with the sphere and texture swapped for a panorama's (RESEARCH 23). The game's
skies are small spheres (radius 150-350) drawn around the camera; L3_E2's 21000-unit cube shape didn't show.
"""
import math

from . import p3d, roombuild

TEMPLATE = "L4_E3"
SHADER, MESH = "skybox_nina_pure3dSimpleShader", "pSphere1Shape"
RADIUS = 200.0                   # the game's sky spheres are 150-350
MAX_SIZE = 2048                  # panorama texture size (rooms use 1024)


def sky_levels(entries):
    """Levels that have a sky of their own (levels/<L>/Skybox.p3d), from the archive's entry names."""
    out = set()
    for name in entries:
        parts = name.split("\\")
        if len(parts) == 3 and parts[0].lower() == "levels" and parts[2].lower() == "skybox.p3d":
            out.add(parts[1])
    return sorted(out)


def sphere(rings=32, segments=64, radius=RADIUS, turn=0.0):
    """(positions, uvs, triangles) of a sphere seen from inside, for an equirectangular panorama:
    u runs once around (the image's middle, u = 0.5, faces +Z, the way a custom level starts facing; `turn`
    radians turns it about the vertical), v from the bottom (0) to the top (1). The triangles face inward."""
    pos, uv, tris = [], [], []
    for i in range(rings + 1):
        lat = -math.pi / 2 + math.pi * i / rings
        for j in range(segments + 1):
            u = j / segments
            lon = 2 * math.pi * (u - 0.5) + turn
            pos.append((radius * math.cos(lat) * math.sin(lon), radius * math.sin(lat),
                        radius * math.cos(lat) * math.cos(lon)))
            uv.append((u, i / rings))
    row = segments + 1
    for i in range(rings):
        for j in range(segments):
            a, b = i * row + j, i * row + j + 1
            c, d = a + row, b + row
            tris += [(a, c, b), (b, c, d)]
    return pos, uv, tris


def build(read, image_bytes, name="cott_sky", turn=0.0):
    """A Skybox.p3d whose sky is the panorama image (any format Qt reads; 2:1 equirectangular is right).
    read(path) reads the original archive (for the template). `name` keeps the texture apart from other
    levels' skies."""
    root = p3d.load(read(f"levels/{TEMPLATE}/Skybox.p3d"))
    tname = f"{name}.png"
    tex, _alpha = roombuild.texture_chunk(tname, image_bytes, max_size=MAX_SIZE)
    shader = roombuild.shader_chunk(SHADER, tname, two_sided=True)
    pos, uv, tris = sphere(turn=turn)
    mesh = roombuild.mesh_chunk(MESH, SHADER, pos, uv, [0xFFFFFFFF] * len(pos), tris)
    kids = []
    for c in root.children:
        if c.id == roombuild.TEXTURE:
            continue
        if c.id == roombuild.SHADER:
            kids += [tex, shader]
        elif c.id == roombuild.MESH:
            kids.append(mesh)
        else:
            kids.append(c)
    root.children = kids
    return p3d.dump(root)
