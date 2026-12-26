"""Editor core: game data access, project persistence, export and Definitive Edition launch. No UI code.

Data layout (all under Data/, never committed):
    Original/   files extracted from the user's ISO; read-only, never written
    Extracted/  default.rcf contents (derived reference copy)
    Working/    project.json (the user's edits), editor_config.json
    Backups/    timestamped copy of project.json before every save
    Export/de_mods  Definitive Edition overlays
    Cache/      asset index
"""
import copy
import datetime as _dt
import hashlib
import json
import re
import os
import shutil
import subprocess
import sys
import threading

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from cotlib import build, geom, level as levelmod, luabc, luaedit, objectives as objmod, p3d, rcf  # noqa: E402
from cotlib import fighttree, steer as steermod, titans as titansmod  # noqa: E402
from cotlib import collision, customlevel, demods, derun, hubmenu, lighting, modelimport, propbuild, roombuild, songs, teleport  # noqa: E402
from cotlib.recorder import Stub, Event  # noqa: E402
from cotlib.cutscenes import locators as _cutlocs  # noqa: E402

DATA = os.path.join(ROOT, "Data")
ORIGINAL = os.path.join(DATA, "Original")
WORKING = os.path.join(DATA, "Working")
BACKUPS = os.path.join(DATA, "Backups")
CACHE = os.path.join(DATA, "Cache")
PROJECT = os.path.join(WORKING, "project.json")
CONFIG = os.path.join(WORKING, "editor_config.json")
VGMSTREAM = os.path.join(ROOT, "tools", "vgmstream", "vgmstream-cli.exe")   # XMA decoder for music previews

DEFAULT_CONFIG = {
    # tests with a 100% save (Xbox 360 save package, e.g. a downloaded "CrashOTT GameSlot 1"); off by default
    "use_save100": False,
    # Crash of the Titans: Definitive Edition (CrashRecomp, github.com/VitoMiguelF/crashott-pc): its install folder.
    # Mods go in as an rcf overlay (mods\<mod>\rcf\<archive>\<entry>); the game files are never changed.
    "de_dir": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Crash of the Titans Definitive Edition"),
    "de_skip_cinematics": True,
    "save100_package": "",
}
SAVE_CACHE = os.path.join(WORKING, "mojorecomp")  # retain existing unpacked saves


class GameData:
    """Lazy, cached, thread-safe access to the original game data (read-only)."""

    def __init__(self, root=None):
        self.root = root or ORIGINAL   # folder holding default.rcf / default.xex (never written)
        self.lock = threading.RLock()
        self._rcf = None
        self._hash = None
        self._aidx = None
        self._levels = {}
        self._pkgs = {}
        self._templates = None
        self._species = {}
        self.custom_titans = {}        # "Characters:X" -> titan record (project["titans"]), see set_custom_titans
        self.virtual = {}              # archive path (lower case, backslashes) -> bytes shown instead (custom levels)
        self._vnames = {}
        self.previews = {}             # editor-only packages (placed models), never part of a build
        self.prop_packages = {}        # model props' templates -> their new package (set by build_replacements)

    def ready(self):
        return os.path.exists(os.path.join(self.root, "default.rcf"))

    @property
    def rcf(self):
        if self._rcf is None:
            self._rcf = rcf.Rcf(os.path.join(self.root, "default.rcf"))
        return self._rcf

    def read(self, path):
        v = self.virtual.get(_vkey(path))
        if v is not None:
            return v
        v = self.previews.get(_vkey(path))
        if v is not None:
            return v
        return self.read_original(path)

    def model_preview(self, rec):
        """Package path of a placed model's look in the editor (its model at scale 1, around its pivot; the
        viewport moves, turns and scales it like a prop). None when the model can't be read."""
        try:
            path, data = model_preview_package(rec)
        except Exception:  # noqa: BLE001 - a missing / broken model file just shows a marker
            return None
        with self.lock:
            if _vkey(path) not in self.previews:
                self.previews[_vkey(path)] = data
        return path

    def read_original(self, path):
        with self.lock:
            e = self.rcf.find(path)
            return self.rcf.read(e) if e else None

    def exists(self, path):
        return _vkey(path) in self.virtual or self.rcf.find(path) is not None

    def set_virtual(self, files):
        """Show these files instead of (or in addition to) the archive's: the editor's view of a custom level.
        Returns the archive paths whose content changed (callers drop what they cached from them)."""
        with self.lock:
            new = {_vkey(k): v for k, v in files.items()}
            changed = {k for k in set(new) | set(self.virtual) if new.get(k) is not self.virtual.get(k)}
            self.virtual = new
            self._vnames = {_vkey(k): k.replace("/", "\\") for k in files}       # original spelling
            self._levels.clear()
            for k in list(self._pkgs):
                if _vkey(k) in changed:
                    del self._pkgs[k]
            return changed

    # -- names ------------------------------------------------------------------------------------
    @property
    def hashdict(self):
        """(original name -> archive path, archive path -> original name) from hashdictionary.txt."""
        if self._hash is None:
            fwd, rev = {}, {}
            for line in self.read("hashdictionary.txt").decode("latin-1").splitlines():
                parts = line.split()
                if len(parts) != 2:
                    continue
                name, h = parts[0].lower(), parts[1].lower()
                folder = name.split("/")[0]
                sub = name.split("/")[1] if name.count("/") >= 2 and folder == "package" else None
                cand = [f"{folder}\\{sub}\\{h}.p3d"] if sub else []
                cand += [f"{folder}\\{h}.p3d", f"package\\{h}.p3d", f"cinematics\\{h}.p3d"]
                for c in cand:
                    if self.rcf.find(c):
                        fwd[name] = c
                        rev[c.lower()] = name
                        break
            self._hash = (fwd, rev)
        return self._hash

    def nice_name(self, archive_path):
        return self.hashdict[1].get(archive_path.lower(), archive_path)

    def set_custom_titans(self, titans):
        """Custom titans (copies of a character template) behave like their source for packages/sound."""
        self.custom_titans = {t["name"]: t for t in titans or []}
        steermod.custom_bases.clear()
        steermod.custom_bases.update({n: t["source"] for n, t in self.custom_titans.items() if t.get("source")})
        for t in list(self._species):
            if t not in self.custom_titans and self._species[t].get("custom"):
                del self._species[t]

    def template_package(self, template):
        """'StateProps:L1:sp_Whumpa_plantSmall' -> archive path of package/StateProps_L1_sp_Whumpa_plantSmall.p3d"""
        if template in self.custom_titans:
            template = self.custom_titans[template]["source"]
        if template in self.prop_packages:
            return self.prop_packages[template]
        return self.hashdict[0].get("package/" + template.replace(":", "_").lower() + ".p3d")

    # -- asset index (shaders/textures live in shared packages) -----------------------------------
    def asset_index(self):
        if self._aidx is None:
            cpath = os.path.join(CACHE, "assetindex.json")
            if os.path.exists(cpath):
                self._aidx = json.load(open(cpath))
            else:
                idx = {"tex": {}, "shader": {}}
                for e in self.rcf.entries:
                    if not e.name.lower().endswith(".p3d"):
                        continue
                    try:
                        root = p3d.load(self.read(e.name))
                    except ValueError:
                        continue
                    for c in root.children:
                        if c.id == geom.TEXTURE:
                            idx["tex"].setdefault(p3d.read_pstr(c.data, 0)[0].lower(), []).append(e.name)
                        elif c.id == geom.SHADER:
                            idx["shader"].setdefault(p3d.read_pstr(c.data, 0)[0].lower(), []).append(e.name)
                os.makedirs(CACHE, exist_ok=True)
                json.dump(idx, open(cpath, "w"))
                self._aidx = idx
        return self._aidx

    @staticmethod
    def _pick(cands, near):
        folder = near.rsplit("\\", 1)[0].lower() if near else ""
        same = [c for c in cands if c.lower().startswith(folder + "\\")] if folder else []
        return (same or cands)[0]

    def resolve_shader(self, name, near):
        cands = self.asset_index()["shader"].get(name.lower())
        if not cands:
            return None
        root = p3d.load(self.read(self._pick(cands, near)))
        for c in root.children:
            if c.id == geom.SHADER and p3d.read_pstr(c.data, 0)[0].lower() == name.lower():
                return geom.decode_shader(c)
        return None

    def package(self, path):
        """Decoded package (meshes/shaders/textures) with shaders from shared packages resolved."""
        with self.lock:
            if path in self._pkgs:
                return self._pkgs[path]
            data = self.read(path)
            if data is None:
                return None
            pkg = geom.decode_package(data)
            for m in pkg["meshes"]:
                for pr in m["prims"]:
                    if pr["shader"] not in pkg["shaders"]:
                        sh = self.resolve_shader(pr["shader"], path)
                        if sh:
                            pkg["shaders"][pr["shader"]] = sh
            pkg["path"] = path
            self._pkgs[path] = pkg
            return pkg

    def texture_png(self, name, near):
        """PNG bytes for a texture name: the package itself first, then the shared index."""
        pkg = self._pkgs.get(near)
        if pkg and name in pkg["textures"]:
            return pkg["textures"][name]
        cands = self.asset_index()["tex"].get(name.lower(), [])
        if not cands:
            return None
        path = self._pick(cands, near)
        root = p3d.load(self.read(path))
        for c in root.children:
            if c.id == geom.TEXTURE and p3d.read_pstr(c.data, 0)[0].lower() == name.lower():
                return geom.decode_texture(c)[1]
        return None

    # -- levels -----------------------------------------------------------------------------------
    def levels(self):
        """The game's levels, then the project's custom levels (virtual files, see set_virtual)."""
        names = set()
        for e in self.rcf.entries:
            parts = e.name.split("\\")
            if len(parts) == 3 and parts[0] == "levels" and parts[2].lower() == "spawn_normal.lua":
                names.add(parts[1])
        extra = {self._vnames.get(k, k).split("\\")[1] for k in self.virtual
                 if k.startswith("levels\\") and k.endswith("\\spawn_normal.lua")}
        return sorted(names) + sorted(extra - names)

    def level_rooms(self, lvl):
        data = self.read(f"levels/{lvl}/LevelPackages.p3d")
        if not data:
            return []
        rooms = []
        for c in p3d.load(data).children:
            if c.id != 0xD8532102:
                continue
            name, _ = p3d.read_pstr(c.data, 4)
            pkgs = []
            for ch in c.children:
                if ch.id != 0xD8532101:
                    continue
                ref, _ = p3d.read_pstr(ch.data, 4)
                if "/" not in ref:
                    continue  # shared assets (fx, props) are drawn through their actors
                path = "package\\" + ref.replace("/", "\\") + ".p3d"
                if self.exists(path):
                    pkgs.append(path)
            rooms.append({"name": name, "packages": pkgs})
        return rooms

    def level(self, lvl):
        with self.lock:
            if lvl not in self._levels:
                objs = levelmod.LevelSource(lambda p: self.read(p), lvl).objects()
                for o in objs:
                    if o.get("template"):
                        o["package"] = self.template_package(o["template"])
                locs = build.read_level_locators(self.read("levels/leveldata.p3d")).get(lvl, {})
                self._levels[lvl] = {
                    "name": lvl, "objects": objs, "rooms": self.level_rooms(lvl),
                    "level_locators": {k: {"position": v[0], "rotation": v[1]} for k, v in locs.items()}}
            return self._levels[lvl]

    # -- templates / species ----------------------------------------------------------------------
    def templates(self):
        """Every template actor the game defines, with its model package (if any)."""
        if self._templates is None:
            out = {}
            for script, gname in (("script/SpawnableTemplateActor.lua", "TemplateActorFunctions"),
                                  ("script/NonSpawnableTemplateActor.lua", "NonSpawnableTemplateActorFunctions")):
                data = self.read(script)
                if not data:
                    continue
                _proto, rec = levelmod.record(data)
                t = rec.vm.G.hash.get(gname)
                for name in (getattr(t, "fields", {}) or {}):
                    if isinstance(name, str):
                        out[name] = {"name": name, "category": name.split(":")[0],
                                     "spawnable": gname == "TemplateActorFunctions",
                                     "package": self.template_package(name)}
            self._templates = sorted(out.values(), key=lambda x: x["name"].lower())
        return self._templates

    def read_archive(self, archive, path):
        """Read a file from another archive of the game (sound1.rcf, english.rcf, ...)."""
        v = self.virtual.get(_vkey(f"{archive}::{path}"))
        if v is not None:
            return v
        return self.read_archive_original(archive, path)

    def read_archive_original(self, archive, path):
        with self.lock:
            self._arcs = getattr(self, "_arcs", {})
            if archive not in self._arcs:
                self._arcs[archive] = rcf.Rcf(os.path.join(self.root, archive))
            a = self._arcs[archive]
            e = a.find(path)
            return a.read(e) if e else None

    def music_file(self, stream):
        """Decoded .wav of a music stream ('crash_idea03b_boss_fight' or 'sounds/music/...'), cached in
        Data/Cache/music. Uses tools/vgmstream (XMA decoder). None if not found."""
        from cotlib import music as musicmod
        name = stream.replace("/", "\\").rsplit("\\", 1)[-1].lower()
        out = os.path.join(CACHE, "music", name + ".wav")
        if os.path.exists(out):
            return out
        if getattr(self, "_streams", None) is None:
            self.read_archive("sound1.rcf", "x")
            self.read_archive("sound2.rcf", "x")
            self._streams = musicmod.stream_index({k: self._arcs[k] for k in ("sound1.rcf", "sound2.rcf")})
        hit = self._streams.get(name)
        if hit is None or not os.path.exists(VGMSTREAM):
            return None
        os.makedirs(os.path.dirname(out), exist_ok=True)
        src = out[:-4] + ".rsd"
        with open(src, "wb") as f:
            f.write(self.read_archive(*hit))
        subprocess.run([VGMSTREAM, "-o", out, "-l", "1", "-f", "0", src], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os.remove(src)
        return out if os.path.exists(out) else None

    def sound_scripts(self):
        """{"zscripts/x.p3d": [(group, kind, [entries])]} of every sound script (sound1/sound2.rcf), cached."""
        if getattr(self, "_sound_scripts", None) is None:
            from cotlib import music as musicmod
            self._sound_scripts = {}
            for arc in ("sound1.rcf", "sound2.rcf"):
                self.read_archive(arc, "x")
                for e in self._arcs[arc].entries:
                    n = e.name.replace("\\", "/").lower()
                    if "/zscripts/" not in n or not n.endswith(".p3d"):
                        continue
                    try:
                        _head, chunks = musicmod.load(self._arcs[arc].read(e))
                    except Exception:
                        continue
                    groups = []
                    for cid, h, body in chunks:
                        if cid == 0x1000001:
                            g, kind, entries = musicmod.sequence_entries(h + body)
                            if g and entries:
                                groups.append((g, kind, entries))
                    self._sound_scripts["zscripts/" + n.rsplit("/", 1)[-1]] = groups
        return self._sound_scripts

    def sound_catalog(self, level):
        """The sound groups a cutscene of `level` can play: [{"group", "kind", "entries", "file"}] (music left out).
        Verified in game 2026-12-02 (recorded audio, L1_E1): the level's own sound scripts, the boot ones (fe.p3d:
        FE_SFX ...) and the global character / common ones play; of props.p3d only the groups the Global section
        lists under "Objects" (the collectables': c_mojoS, c_1up ...) do - "bombs" stays silent even when listed
        for the level or globally (its sounds load with the props that use them)."""
        from cotlib import music as musicmod
        secs = musicmod.package_sections(self.read_archive("sound1.rcf", "sound/zscripts/packages.txt"))
        scripts = self.sound_scripts()
        files = ((secs.get(level) or {}).get("files", []) + (secs.get("BootUp") or {}).get("files", [])
                 + (secs.get("Global") or {}).get("files", []))
        listed = {o[4:] for o in (secs.get("Global") or {}).get("objects", []) if o.startswith("obj:")}
        out, seen = [], set()
        for f in files:
            for g, kind, entries in scripts.get(f, []):
                if kind == "MUSIC" or g in seen or (f == "zscripts/props.p3d" and g.lower() not in listed):
                    continue
                seen.add(g)
                out.append({"group": g, "kind": kind, "entries": entries, "file": f})
        return out

    def sound_bank(self, template):
        """char_*.p3d sound bank (in sound1/sound2.rcf) containing the species' dialogue name (obj:Koala...)."""
        self._banks = getattr(self, "_banks", None)
        if self._banks is None:
            self._banks = {}
            for arc in ("sound1.rcf", "sound2.rcf"):
                self.read_archive(arc, "x")
                for e in self._arcs[arc].entries:
                    n = e.name.replace("\\", "/")
                    if "/zscripts/char_" in n:
                        self._banks[os.path.basename(n)] = self._arcs[arc].read(e).lower()
        sp = self.species(template) or {}
        name = ((sp.get("behaviours") or {}).get("m_SoundDialogueBehaviour") or {}).get("sound_name_text")
        if not name:
            return None
        hits = sorted(b for b, d in self._banks.items() if name.lower().encode() in d)
        return hits[0] if hits else None

    def spawnable_templates(self):
        """Templates defined globally in script/SpawnableTemplateActor.lua (characters, collectables...)."""
        return [t["name"] for t in self.templates() if t.get("spawnable")]

    def species(self, template):
        """Run the game's own template function for one template; return the behaviour fields it sets.
        These are species-level values shared by every actor spawned from the template."""
        if template in self._species and not self._species[template].get("custom"):
            return self._species[template]
        if template in self.custom_titans:
            t = self.custom_titans[template]
            src = self.species(t["source"])
            if src is None:
                return None
            beh = json.loads(json.dumps(src["behaviours"]))
            fields = t.get("stats", {})
            if t.get("custom_rig"):
                from cotlib import customtitan
                fields = dict(fields, **customtitan.stats(t,self))
            for key, v in fields.items():
                b, f = key.split(".", 1)
                beh.setdefault(b, {})[f] = v
            out = dict(src, template=template, behaviours=beh, custom=True)
            self._species[template] = out
            return out
        for script, gname in (("script/SpawnableTemplateActor.lua", "TemplateActorFunctions"),
                              ("script/NonSpawnableTemplateActor.lua", "NonSpawnableTemplateActorFunctions")):
            _proto, rec = levelmod.record(self.read(script))
            t = rec.vm.G.hash.get(gname)
            fn = getattr(t, "fields", {}).get(template) if t is not None else None
            if fn is None:
                continue
            holder = Event("TEMPLATE", [], [], 0, 0)
            actor = Stub(rec, "actor", holder)
            rec.owner_of[id(actor)] = holder
            rec.context = holder
            start = len(rec.events)
            rec.vm.call(fn, [actor])
            beh = {}
            for e in rec.events[start:]:
                if e.path.endswith(":GetBehaviourByName") and e.args:
                    beh.setdefault(e.args[0], {}).update({k: levelmod._val_json(v) for _p, k, v, _o in e.writes})
            cls = next((e.args[0].path for e in rec.events[start:]
                        if e.path == "newActor" and e.args and isinstance(e.args[0], Stub)), None)
            self._species[template] = {"template": template, "class": cls, "script": script, "behaviours": beh}
            return self._species[template]
        return None


# -------------------------------------------------------------------------------------------------
# persistence


def _vkey(path):
    return path.replace("/", "\\").lower()


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return json.loads(json.dumps(default))


def save_json(path, obj, backup=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if backup and os.path.exists(path):
        os.makedirs(BACKUPS, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, os.path.join(BACKUPS, f"{os.path.basename(path)}.{stamp}"))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


# Projects: one JSON file each (Projects/<name>.cotproj). PROJECT is the legacy single-project file; tests point it
# at a scratch file. The editor remembers the last project and a short recent list in the editor config.
PROJECTS = os.path.join(ROOT, "Projects")
PROJECT_EXT = ".cotproj"


def new_project():
    return {"levels": {}, "attack_power_v2": True}


def load_project(path=None):
    project = load_json(path or PROJECT, new_project())
    objmod.migrate_project(project)
    return project


def save_project(project, path=None):
    save_json(path or PROJECT, project)


def project_name(path):
    return os.path.splitext(os.path.basename(path))[0]


def last_project_path():
    """The project to open at start: the last one used, else the legacy project.json migrated into Projects/."""
    cfg = get_config()
    last = cfg.get("last_project")
    if last and os.path.exists(last):
        return last
    os.makedirs(PROJECTS, exist_ok=True)
    first = os.path.join(PROJECTS, "My Project" + PROJECT_EXT)
    if not os.path.exists(first):
        save_json(first, load_json(PROJECT, new_project()), backup=False)    # keeps the old file untouched
    remember_project(first)
    return first


def remember_project(path):
    cfg = get_config()
    path = os.path.abspath(path)
    cfg["last_project"] = path
    cfg["recent_projects"] = [path] + [p for p in cfg.get("recent_projects", []) if p != path and os.path.exists(p)][:7]
    save_config(cfg)


def get_config():
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_json(CONFIG, {}))
    for key in ("runtime", "emulator_exe", "emulator_args", "mojo_exe", "mojo_args",
                "debug_autodrive", "debug_slot", "game_dir"):
        cfg.pop(key, None)
    return cfg


def save_config(cfg):
    save_json(CONFIG, cfg, backup=False)


# -------------------------------------------------------------------------------------------------
# export / launch


def _volume_model(gd):
    """A trigger box setup function from the game's own level (for scripts without one: custom levels)."""
    if not hasattr(gd, "_vol_model"):
        gd._vol_model = luaedit.volume_setup_model(luabc.load(gd.read_original("levels/L1_E1/spawn_normal.blua")))
    return gd._vol_model


def bake_models(gd, lvl, models, repl, log=print):
    """Placed models of a story level into its room packages: each goes into the room around its position
    (streamgraph), its textures / shaders / meshes added to the room's package that holds the room collision,
    its collision triangles appended to that collision (collision.merge keeps the room's own triangles and
    surface materials)."""
    sg = gd.read(f"levels/{lvl}/streamgraph.lua")
    hulls = levelmod.stream_rooms(sg) if sg else []
    rooms = {r["name"]: r for r in gd.level(lvl)["rooms"]}
    for rec in models:
        rname = levelmod.room_for_point(hulls, rec["position"]) or next(iter(rooms), None)
        room = rooms.get(rname)
        if room is None or not room["packages"]:
            log(f"warning: {lvl}: model {rec['name']} is outside every room, left out")
            continue
        target = None
        for path in room["packages"]:
            data = repl.get(path) or gd.read(path)
            root = p3d.load(data)
            if any(c.id == collision.ID_COLLISION and p3d.read_pstr(c.data, 0)[0] == "room_collision"
                   for c in root.children):
                target = (path, root)
                break
        if target is None:
            path = room["packages"][0]
            target = (path, p3d.load(repl.get(path) or gd.read(path)))
        path, root = target
        mdata, _info = model_package(rec)
        mroot = p3d.load(mdata)
        mcol = next((c for c in mroot.children if c.id == collision.ID_COLLISION), None)
        add = [c for c in mroot.children if c.id != collision.ID_COLLISION]
        at = next((i for i, c in enumerate(root.children) if c.id == collision.ID_COLLISION), len(root.children))
        root.children[at:at] = add
        if mcol is not None:
            info = collision.read(mcol)
            tris = [t[:3] for t in info["tris"]]
            ci = next((i for i, c in enumerate(root.children) if c.id == collision.ID_COLLISION
                       and p3d.read_pstr(c.data, 0)[0] == "room_collision"), None)
            if ci is None:
                root.children.append(collision.build(info["verts"], tris))
            else:
                root.children[ci] = collision.merge(root.children[ci], info["verts"], tris)
        repl[path] = p3d.dump(root)
        log(f"{lvl}: model {rec['name']} built into room {rname} ({path}, "
            f"{len(add)} chunk(s), {len(collision.read(mcol)['tris']) if mcol is not None else 0} collision triangles)")


def build_aim(gd, repl, log=print):
    """Cutscenes aim ranged titans' shots (steer titan): the ranged fight trees' AI shots call the aim helpers
    (cotlib/steer.py), which the template script defines. Without an aim the shots are the game's own."""
    script = repl.get(titansmod.SCRIPT) or gd.read(titansmod.SCRIPT)
    repl[titansmod.SCRIPT] = titansmod.add_lua_helpers(script, steermod.HELPERS)
    for path in steermod.TREES:
        new, n = steermod.patch_tree(repl.get(path) or gd.read(path))
        if n:
            repl[path] = new
            log(f"{path}: {n} AI shot(s) can be aimed by cutscenes")


def link_teleports(gd, lvl, ledits, repl, log=print):
    """The rooms the level's teleports go to are streamed in from the rooms they start in: the game ignores a
    teleport into a room that isn't (its own teleports all go to an adjacent room)."""
    sg = gd.read(f"levels/{lvl}/streamgraph.lua")
    pairs, warnings = teleport.links(ledits, levelmod.stream_rooms(sg) if sg else [])
    warnings += [f"{a['name']} comes out inside {b['name']}, which teleports Crash again at once"
                 for a, b in teleport.loops(ledits)]
    for w in warnings:
        log(f"warning: {lvl}: {w}")
    if not pairs:
        return
    for ext in levelmod.SCRIPT_EXTS:
        path = f"levels/{lvl}/streamgraph{ext}"
        data = repl.get(path) or gd.read(path)
        if data is not None:
            repl[path] = teleport.add_links(data, pairs)
    for src, to in pairs:
        log(f"{lvl}: room {src} now also loads {to} (a teleport goes there)")


def build_replacements(gd, project, test=None, log=print):
    """Apply project edits to the original files; returns {archive path: new bytes}."""
    repl = {}
    groups_needed = {}
    room_needs = {}
    if objmod.migrate_project(project):        # battles at the old default attack power (most titans never attacked)
        log("battles at the old default attack power (200) now use 2000: their titans attack again")
    gd.set_custom_titans(project.get("titans", []))
    patrols = {t["name"]:t["custom_rig"].get("patrol_radius",10.0) for t in project.get("titans",[])
               if t.get("custom_rig",{}).get("ai")=="Patrol" and not t["custom_rig"].get("behavior_on")}
    from cotlib import behavior
    graphs = {t["name"] for t in project.get("titans", []) if behavior.active(t.get("custom_rig") or {})}
    if project.get("titans"):
        build_titans(gd, project["titans"], repl, log, project)
    if steermod.needs_aim(project):
        build_aim(gd, repl, log)
    gd.prop_packages = {}
    for lvl, ledits in project.get("levels", {}).items():
        prop_src = None
        if teleport.teleports(ledits):
            link_teleports(gd, lvl, ledits, repl, log)
            ledits = teleport.expand(ledits)       # their destinations' locators and portals
        mprops = [a for a in ledits.get("added", []) if propbuild.is_prop(a)]
        gprops = [a for a in ledits.get("added", []) if propbuild.is_moving_game_prop(a)]
        prop_src = []
        if mprops:                     # models placed as props: their own package + a template, like a prop's
            prop_src.append(build_model_props(gd, lvl, mprops, repl, log))
        if gprops:                     # the game's props on a path: platform copies drawing their own models
            src, ok = build_moving_props(gd, lvl, gprops, log)
            if src is not None:
                prop_src.append(src)
            gprops = [a for a in gprops if propbuild.moving_template_name(a["uid"]) in ok]   # the rest stand still
        if mprops or gprops:
            ledits = dict(ledits, added=[propbuild.as_prop_record(a) if propbuild.is_prop(a) else
                                         propbuild.as_moving_record(a) if any(a is g for g in gprops) else a
                                         for a in ledits.get("added", [])])
            holds = [propbuild.hold_objective(a) for a in mprops + gprops
                     if (a.get("path") or {}).get("points") and (a.get("path") or {}).get("start") == "message"]
            if holds:                  # started by a "Move object" action: held still from the level's start
                ledits = dict(ledits, objectives=list(ledits.get("objectives", [])) + holds)
        scripts = {k.split("|")[0] for k in ledits.get("transforms", {})}
        scripts |= {k.split("|")[0] for k in ledits.get("replace", {})}
        scripts |= {k.split("|")[0] for k in ledits.get("delete", [])}
        scripts |= {levelmod.ADD_SCRIPT[a["type"]] for a in ledits.get("added", []) if levelmod.ADD_SCRIPT.get(a["type"])}
        if any(a["type"] == "volume" and a.get("role") in levelmod.OBJECTIVE_ROLES for a in ledits.get("added", [])):
            scripts.add("objectives")
        ledits = dict(ledits, level=lvl)
        if lvl in {c["level"] for c in custom_levels(project)}:
            ledits["count_spybots"] = True             # results screen: the level's placed spybots
            if any(a["type"] == "prop" and a.get("template") == customlevel.SPYBOT_TEMPLATE
                   for a in ledits.get("added", [])):
                scripts.add("objectives")
        if ledits.get("encounters"):
            scripts |= {"spawn_normal", "objectives"}
            ledits = dict(ledits, encounters=[dict(e, level=lvl, patrols=patrols) for e in ledits["encounters"]])
        if ledits.get("objectives"):
            scripts |= {"spawn_normal", "objectives"}
            objs = ledits["objectives"]
            if lvl in {c["level"] for c in custom_levels(project)}:
                # starting at level load crashes the custom level when Crash respawns (verified in game):
                # start after the level's SpawnPlayer objective instead
                objs = [dict(o, start={"type": "objective", "name": "SpawnPlayer"})
                        if o.get("start", {}).get("type") == "level" else o for o in objs]
            ledits = dict(ledits, objectives=[dict(objmod.without_sight(objmod.resolve_groups(o, ledits.get("groups", {})), graphs), level=lvl, patrols=patrols)
                                              for o in objs])
        if ledits.get("cutscenes"):
            scripts.add("objectives")
            if any(_cutlocs(c) for c in ledits["cutscenes"]):
                scripts.add("spawn_normal")         # the cutscenes' effects' locators
            if lvl in {c["level"] for c in custom_levels(project)}:
                ledits = dict(ledits, cutscenes=[dict(c, start={"type": "objective", "name": "SpawnPlayer"})
                                                 if (c.get("start") or {}).get("type") == "level" else c
                                                 for c in ledits["cutscenes"]])
        if ledits.get("regroup"):
            scripts.add("objectives")
        for script in sorted(scripts):
            n = sum(1 for k in list(ledits.get("transforms", {})) + list(ledits.get("replace", {}))
                    + list(ledits.get("delete", [])) if k.startswith(script + "|"))
            n += sum(1 for a in ledits.get("added", []) if levelmod.ADD_SCRIPT.get(a["type"]) == script)
            n += len(ledits.get("encounters", [])) if script in ("spawn_normal", "objectives") else 0
            n += len(ledits.get("objectives", [])) if script in ("spawn_normal", "objectives") else 0
            for ext in levelmod.SCRIPT_EXTS:
                path = f"levels/{lvl}/{script}{ext}"
                data = gd.read(path)
                if data is None:
                    continue
                out, warns = levelmod.apply_level_edits(data, script, ledits, volume_model=_volume_model(gd))
                for w in warns:
                    log(f"{path}: {w[6:]}" if w.startswith("info: ") else f"warning: {path}: {w}")
                repl[path] = out
            log(f"patched levels/{lvl}/{script}: {n} edit(s)")
        if scripts & {"spawn_normal", "props_normal"}:
            count = levelmod.locator_count(lambda p: repl.get(p) or gd.read(p), lvl)
            if count > levelmod.MAX_LOCATORS:
                log(f"warning: {lvl} has {count} locators (each spawned enemy needs one), but the game only has room for "
                    f"{levelmod.MAX_LOCATORS} and crashes while loading the level: {count - levelmod.MAX_LOCATORS} too many")
        # props placed in this level (added, or originals given another template) need (1) their template
        # defined in the level's own NonSpawnableTemplateActor script and (2) their model package loaded by
        # the room around them. Without (1) the level never finishes loading (verified in game).
        models = [a for a in ledits.get("added", []) if a["type"] == "model"]
        if models and lvl not in {c["level"] for c in custom_levels(project)}:
            bake_models(gd, lvl, models, repl, log)         # custom levels build them into their own rooms
        base = {o["key"]: o for o in gd.level(lvl)["objects"]}
        props = [a for a in ledits.get("added", []) if a["type"] == "prop"]
        from cotlib import cutscenes as _cm
        props += [p for cut in ledits.get("cutscenes", []) for p in _cm.vfx_props(cut)]   # cutscene effects
        for key, rep in ledits.get("replace", {}).items():
            o = base.get(key)
            if o is not None and o["kind"] == "prop":
                pos = ledits.get("transforms", {}).get(key, {}).get("position") or o["position"]["v"]
                props.append({"type": "prop", "name": o["name"], "template": rep["template"], "position": pos})
        spawnable = set(gd.spawnable_templates())
        needed = sorted({a["template"] for a in props} - spawnable)
        if needed:
            tpath = f"levels/{lvl}/NonSpawnableTemplateActor.blua"
            tdata = gd.read(tpath)
            if tdata is None:
                log(f"warning: {lvl} has no template script; props may not load")
            else:
                target = luabc.load(tdata)
                order = [a.get("template_from") for a in props if a.get("template_from")]
                order += [x for x in gd.levels() if x not in order and x != lvl]
                srcs = [luabc.load(d) for d in (gd.read(f"levels/{x}/NonSpawnableTemplateActor.blua") for x in order) if d]
                srcs[:0] = prop_src or []
                g = gd.read("script/NonSpawnableTemplateActor.lua")
                if g:
                    srcs.append(luabc.load(g))
                glob_helpers = set(luaedit.template_index(luabc.load(gd.read("script/SpawnableTemplateActor.lua")))[1])
                added_t, missing_t = luaedit.transplant_templates(target, srcs, needed, glob_helpers)
                if added_t:
                    repl[tpath] = luabc.dump(target)
                    log(f"{lvl}: defined prop template(s) {added_t} for this level")
                for m in missing_t:
                    log(f"warning: {lvl}: template {m} not found in any template script")
        # A template the level already uses only has its model loaded by the rooms its own instances are in
        # (verified: an Uka Uka gate, StateProps:global:sp_gate, placed at L1_E1's start never appeared because
        # L1_E1's gates are in a far-away room). Only same-room use counts as "already loaded".
        sg = gd.read(f"levels/{lvl}/streamgraph.lua")
        rooms = levelmod.stream_rooms(sg) if sg else []
        native_rooms = {}
        for o in base.values():
            if o["kind"] == "prop" and o.get("template") and o.get("position"):
                native_rooms.setdefault(o["template"], set()).add(levelmod.room_for_point(rooms, o["position"]["v"]))
        for a in props:
            if levelmod.room_for_point(rooms, a["position"]) in native_rooms.get(a["template"], ()):
                continue
            if a["template"] not in spawnable:
                groups_needed.setdefault(a["template"], a)
            room_needs.setdefault(lvl, []).append(a)
    # Level-specific prop templates have no package group of their own (their meshes are merged into the
    # source level's room packages), so a pasted one would be invisible. Give each such template a
    # GlobalPackages group {its package + FX}, which the engine loads whenever the template is instantiated
    # (the mechanism global props like StateProps:global:sp_crateLarge already use).
    gp_bytes = repl.get("levels/GlobalPackages.p3d") or gd.read("levels/GlobalPackages.p3d")
    existing = set(build.read_groups(gp_bytes))
    groups, decl_types = {}, {}
    existing_groups = build.read_groups(gp_bytes)
    for tpl, a in sorted(groups_needed.items()):
        if tpl in existing:
            continue
        src = a.get("moving_from")
        if src and src in existing_groups:          # a moving game prop: what its own template loads
            groups[tpl] = list(existing_groups[src])
            continue
        if src:
            pkg = gd.template_package(src)
            if pkg:
                deps, dtypes = template_fx_deps(gd, src)
                groups[tpl] = list(deps or []) + [build.package_ref(pkg)]
                decl_types.update(dtypes or {})
            continue
        pkg = gd.template_package(tpl)
        if not pkg:
            log(f"warning: no model package for {tpl}")
            continue
        if a.get("model_prop"):
            deps, dtypes = [], {}
        else:
            deps, dtypes = (a.get("deps"), a.get("dep_decls")) if a.get("deps") else template_fx_deps(gd, tpl)
        groups[tpl] = list(deps or []) + [build.package_ref(pkg)]
        decl_types.update(dtypes or {})
    if groups:
        gp_bytes, n_new, grefs = build.add_template_groups(gp_bytes, groups, decl_types)
        repl["levels/GlobalPackages.p3d"] = gp_bytes
        first = build.next_global_index(gp_bytes)
        for x in gd.levels():
            lp = gd.read(f"levels/{x}/LevelPackages.p3d")
            if lp:
                repl[f"levels/{x}/LevelPackages.p3d"] = build.renumber_level_declarations(lp, first, grefs)
        log(f"package groups added for {sorted(groups)} ({n_new} new global declaration(s))")
    # Music from other chapters: copy the chosen cues (and their tracks) into the level's own music set.
    from cotlib import music as musicmod
    for lvl, ledits in project.get("levels", {}).items():
        wanted = sorted(objmod.music_imports(ledits.get("objectives", []), lvl))
        if not wanted:
            continue
        key = f"sound1.rcf::sound/zscripts/{lvl.lower()}.p3d"
        cur = repl.get(key) or gd.read_archive("sound1.rcf", f"sound/zscripts/{lvl.lower()}.p3d")
        sources = [(src, gd.read_archive("sound1.rcf", f"sound/zscripts/{src.lower()}.p3d"), cue) for src, cue in wanted]
        repl[key], names = musicmod.import_into_script(cur, lvl, sources)
        log(f"{lvl}: music {', '.join(names)} copied into {lvl}_music")
    # Characters the level doesn't use natively: load their package group with the level, the way levels that
    # really use them do (e.g. L2_E1_loading lists characters_koala + the Fodder fight tree).
    for lvl, ledits in project.get("levels", {}).items():
        native = {o.get("template") for o in gd.level(lvl)["objects"]}
        wanted = {r["template"] for r in ledits.get("replace", {}).values()}
        wanted |= {a.get("overrides", {}).get("2") for a in ledits.get("added", []) if a["type"] == "spawn"}
        wanted |= {en["species"] for enc in ledits.get("encounters", []) for en in enc.get("enemies", [])}
        wanted |= {a["species"] for o in ledits.get("objectives", []) for a in objmod.spawns(o)}
        chars = sorted(t for t in wanted - native if isinstance(t, str) and t.startswith("Characters:"))
        if not chars:
            continue
        # sound banks: the crash fix (verified in game: Koala/Eelectric crashed at spawn in L1_E1 until their
        # char_*.p3d bank was added to the level's list in sound1.rcf's packages.txt)
        banks = [b for b in (gd.sound_bank(t) for t in chars) if b]
        if any(t.get("custom_rig") and t["name"] in chars for t in project.get("titans",[])):
            from cotlib import titanvoice
            banks = sorted(set(banks) | {"char_tiny.p3d","char_spike.p3d",titanvoice.VOICE_FILE})
        if banks:
            pk_key = "sound1.rcf::sound/zscripts/packages.txt"
            cur = repl.get(pk_key) or gd.read_archive("sound1.rcf", "sound/zscripts/packages.txt")
            cur, added_b = build.add_level_sound_banks(cur, lvl, banks)
            if added_b:
                repl[pk_key] = cur
                log(f"{lvl}: level now loads sound bank(s) {added_b}")
        groups_all = build.read_groups(gp_bytes)
        refs = [r for t in chars for r in groups_all.get(t, [])]
        load_group = f"{lvl}_loading" if f"{lvl}_loading" in groups_all else lvl   # SoundTest has none
        gp_bytes, added = build.ensure_room_packages(gp_bytes, load_group, list(dict.fromkeys(refs)),
                                                     build.read_declarations(gp_bytes))
        repl["levels/GlobalPackages.p3d"] = gp_bytes
        log(f"{lvl}: level now loads {chars} at start ({len(added)} package(s))")
    # Verified in game: a prop's model loads when (a) its package is declared *globally* and (b) the room
    # around the prop references it (refCount updated). A level-local declaration is not enough.
    glob = build.read_declarations(gp_bytes)
    for lvl, props in room_needs.items():
        lp_path = f"levels/{lvl}/LevelPackages.p3d"
        lp = repl.get(lp_path) or gd.read(lp_path)
        sg = gd.read(f"levels/{lvl}/streamgraph.lua")
        rooms = levelmod.stream_rooms(sg) if sg else []
        room_names = set(build.read_room_refs(lp))
        for a in props:
            pkg = gd.template_package(a["template"])
            room = levelmod.room_for_point(rooms, a["position"])
            if room not in room_names:
                log(f"warning: {a['name']} is outside every room of {lvl}; it may not appear")
                continue
            refs = ([build.package_ref(pkg)] if pkg else []) + groups.get(a["template"], [])
            refs = [r for r in dict.fromkeys(refs) if r in glob]
            lp, added = build.ensure_room_packages(lp, room, refs, glob)
            if added:
                log(f"{lvl}: room {room} now loads {added}")
        repl[lp_path] = lp
    ld = gd.read("levels/leveldata.p3d")
    changed = False
    for lvl, ledits in project.get("levels", {}).items():
        for loc, val in ledits.get("level_locators", {}).items():
            ld = build.set_level_locator(ld, lvl, loc, position=val.get("position"), rotation=val.get("rotation"))
            changed = True
    if test:
        # Verified in game (MojoRecomp, 2026-10-04): moving PlayerSpawnPosition *within* the level's start room
        # works; moving it into another room (even with the start room rewritten) leaves the game on the loading
        # screen. Levels like L1_E1 start in a small holding room while the intro streams, so arbitrary
        # "test here" needs a post-intro teleport instead (not implemented yet). Never export a hanging build.
        sg = gd.read(f"levels/{test['level']}/streamgraph.lua")
        room = levelmod.room_for_point(levelmod.stream_rooms(sg), test["position"]) if sg else None
        start_room = build.level_start_room(ld, test["level"])
        if room and room == start_room:
            ld = build.set_level_locator(ld, test["level"], "PlayerSpawnPosition",
                                         position=test["position"], rotation=test.get("rotation"))
            changed = True
            log(f"test start: {test['level']} PlayerSpawnPosition -> {[round(v, 3) for v in test['position']]} "
                f"(inside start room {start_room})")
        else:
            log(f"warning: test start is in {room or 'no room'}, but {test['level']} must start in {start_room}; "
                f"moving the spawn there hangs the level load. Test start ignored for this export "
                f"(post-intro teleport is the next milestone).")
    if changed:
        repl["levels/leveldata.p3d"] = ld
    return repl


_fx_cache = {}


def template_fx_deps(gd, template):
    """FX packages loaded around an original instance of `template` (breakables spawn debris from them)."""
    if template not in _fx_cache:
        from . import editops
        _fx_cache[template] = ([], {})
        for lvl in gd.levels():
            o = next((o for o in gd.level(lvl)["objects"] if o.get("template") == template and o.get("position")), None)
            if o is not None:
                _fx_cache[template] = editops.fx_dependencies(gd, lvl, o["position"]["v"])
                break
    return _fx_cache[template]


def _qimage_b64(b64):
    import base64
    from PySide6.QtGui import QImage
    q = QImage()
    q.loadFromData(base64.b64decode(b64))
    return q


def rgba_from_png(b64, w, h):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    q = _qimage_b64(b64)
    if q.width() != w or q.height() != h:
        q = q.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    q = q.convertToFormat(QImage.Format.Format_RGBA8888)
    return bytes(q.constBits())[:w * h * 4]


def gray_from_png(b64, w, h):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    q = _qimage_b64(b64)
    if q.width() != w or q.height() != h:
        q = q.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    q = q.convertToFormat(QImage.Format.Format_Grayscale8)
    bpl = q.bytesPerLine()
    raw = bytes(q.constBits())
    return b"".join(raw[y * bpl:y * bpl + w] for y in range(h))


def titan_skin_name(titan, kind):
    return f"{titan['name'].split(':')[-1]}_{kind}.tga"


def build_titans(gd, titans_list, repl, log, project=None):
    """Custom titans: template copies in the template script, skins appended to the source's model package,
    a GlobalPackages load group per copy (the source's packages)."""
    import base64
    script = repl.get(titansmod.SCRIPT) or gd.read(titansmod.SCRIPT)
    gp = repl.get("levels/GlobalPackages.p3d") or gd.read("levels/GlobalPackages.p3d")
    groups = build.read_groups(gp)
    new_groups = {}
    launchers = []
    custom = {x["name"]: x["source"] for x in titans_list}
    if any(x.get("custom_rig") for x in titans_list):
        # Sounds and voices go through the game's own systems (titanvoice): each custom titan gets its own
        # sound name with Spike's effect rules and its dialogue lines; WAV clips become new stand-in streams.
        global LAST_VOICE_AUDIO
        from cotlib import customtitan, titanvoice, titansfx
        import copy as _copy

        def sfx(cfg):
            # The timeline's Sound keys (titansfx), numbered as customtitan.compile_species numbers them.
            cfg = _copy.deepcopy(cfg)
            titansfx.migrate(cfg)
            return titansfx.plan(cfg)[1]
        LAST_VOICE_AUDIO = titanvoice.build(gd, [(customtitan.identifier(x), titanvoice.lines(x["custom_rig"]),
                                                  sfx(x["custom_rig"]))
                                                 for x in titans_list if x.get("custom_rig")], repl)
    for t in titans_list:
        src = t["source"]
        ammo = []
        if t.get("custom_rig"):
            from cotlib import customtitan, roll
            ammo = customtitan.launcher_ammo(t["custom_rig"])
        actor = "Characters:Battler" if ammo else src
        fmap = {f"{f['behaviour']}.{f['field']}": f for f in titansmod.field_map(script, actor)}
        changes = {}
        stats = dict(t.get("stats", {}))
        if t.get("custom_rig"):
            if ammo:
                for name in ammo:
                    if not name.startswith("Weapons:Projectile:") or custom.get(name,name) not in groups:
                        raise ValueError(f"{t['name']}: missing projectile {name}. Choose another projectile in Combo.")
                stats = {**customtitan.launcher(t,gd,fmap),**stats}
                launchers.append(t)
            stats.update(customtitan.stats(t,gd,project))
        # skins are palettes over the source's indexed skin texture: new palettes go into the source's model
        # package and every skin slot the species uses points at them (normal = idle look, jacked = tattoos)
        pals = []
        for kind, b64 in (t.get("palettes") or {}).items():
            if not b64:
                continue
            name = titan_skin_name(t, kind)
            pals.append(titansmod.palette_chunk(name, base64.b64decode(b64)))
            prefix = f"m_RenderBehaviour.{kind}_skin_"
            for k, f in fmap.items():
                if k.startswith(prefix) and (f["value"] or k.endswith("_1_texture")):
                    stats[k] = name
        # repaint: a renamed copy of the source's model whose materials use the new textures
        model_pkg = None
        skin = t.get("skin") or {}
        if any((t.get("textures") or {}).values()) or skin.get("body"):
            pkg = gd.template_package(src)
            cur = repl.get(pkg) or gd.read(pkg)
            short = t["name"].split(":")[-1]
            drawable = fmap["m_RenderBehaviour.drawable_entity"]["value"]
            chunks = {}
            if skin.get("body"):
                # editable skin: rebuilt 256-colour texture + own normal/jacked palettes (tattoo shape and colour)
                render_fields = {k.split(".", 1)[1]: f["value"] for k, f in fmap.items()
                                 if k.startswith("m_RenderBehaviour.")}
                orig, _variants = titansmod.titan_skin(cur, render_fields, t.get("skin_variant"))
                if orig is None:
                    raise ValueError(f"{t['name']}: {src} has no palette skin; use texture repaints instead")
                w, h = orig["w"], orig["h"]
                body = rgba_from_png(skin["body"], w, h) if skin.get("body") else orig["body"]
                glow = rgba_from_png(skin["glow"], w, h) if skin.get("glow") else orig["glow"]
                mask = gray_from_png(skin["mask"], w, h) if skin.get("mask") else orig["mask"]
                idx, pn, pj = titansmod.build_skin(w, h, body, mask, glow)
                # the engine finds the skin texture by the normal palette's name (in the game's data the texture
                # and its normal palette share a name, e.g. spike_normal.bmp), so they must match
                tname = f"{short}_normal.bmp"
                chunks[orig["texture"]] = titansmod.indexed_texture_chunk(
                    titansmod.find_texture_chunk(cur, orig["texture"]), tname, w, h, idx, pn)
                pals.append(titansmod.palette_chunk(f"{short}_normal.bmp", pn))
                pals.append(titansmod.palette_chunk(f"{short}_jacked.bmp", pj))
                for k, f in fmap.items():
                    if k.startswith("m_RenderBehaviour.") and "_skin_" in k and (f["value"] or k.endswith("_1_texture")):
                        stats[k] = f"{short}_{'jacked' if '.jacked_' in k else 'normal'}.bmp"
            for old, img in (t.get("textures") or {}).items():
                if old in chunks:
                    continue
                if not img or not img.get("mips"):
                    continue
                mips = [(m["w"], m["h"], base64.b64decode(m["png"]), bool(m.get("alpha"))) for m in img["mips"]]
                chunks[old] = titansmod.texture_chunk(f"{short}_{old.rsplit('.', 1)[0]}.png", mips)
            if chunks:
                new_drawable = f"{drawable}_{short}".lower()
                repl[pkg] = titansmod.copy_model(cur, drawable, new_drawable, chunks)
                stats["m_RenderBehaviour.drawable_entity"] = new_drawable
                model_pkg = pkg
        # projectile look: copies of its effects with the new textures (fx_textures) + a copied state-prop definition
        if src.startswith("Weapons:") and (any((t.get("fx_textures") or {}).values()) or t.get("fx_colour")
                                           or t.get("size", 1.) != 1.):
            from cotlib import fx as fxmod
            short = t["name"].split(":")[-1]
            pkg = gd.template_package(src)
            group = {r: (repl.get(f"package/{r}.p3d") or gd.read(f"package/{r}.p3d") or gd.read(f"fx/{r}.p3d"))
                     for r in groups.get(src, [])}
            idx = fxmod.index({k: v for k, v in group.items() if v})
            drawable = fmap["m_StatePropBehaviour.drawable_entity"]["value"]

            def tex_maker(img):
                mips = [(m["w"], m["h"], base64.b64decode(m["png"]), bool(m.get("alpha"))) for m in img["mips"]]
                return lambda name: titansmod.texture_chunk(name, mips)
            new_tex = {old: tex_maker(img) for old, img in (t.get("fx_textures") or {}).items()
                       if img and img.get("mips")}
            new_drawable, front, back = fxmod.projectile_visual(idx, drawable, f"_{short}", new_tex,
                                                                t.get("fx_colour"), t.get("size", 1.))
            repl[pkg] = fxmod.add_chunks(repl.get(pkg) or gd.read(pkg), front, back)
            stats["m_StatePropBehaviour.drawable_entity"] = new_drawable
            if t.get("size", 1.) != 1.:
                # the scaled copy's hit sphere (its physics ellipsoid stays the original's)
                for f in ("m_IntersectionBehaviour.intersection_volume_text",):
                    if (fmap.get(f) or {}).get("value") == drawable:
                        stats[f] = new_drawable
            model_pkg = pkg
        # hit effect: its own copy (the game's effect, used by the original projectile, is never changed)
        if src.startswith("Weapons:") and (any((t.get("hit_textures") or {}).values()) or t.get("hit_colour")):
            from cotlib import fx as fxmod
            short = t["name"].split(":")[-1]
            pkg = gd.template_package(src)
            group = {r: (repl.get(f"package/{r}.p3d") or gd.read(f"package/{r}.p3d") or gd.read(f"fx/{r}.p3d"))
                     for r in groups.get(src, [])}
            idx = fxmod.index({k: v for k, v in group.items() if v})
            hit = fmap["m_DamagerBehaviour.default_hit_effect_entity"]["value"]

            def hit_maker(img):
                mips = [(m["w"], m["h"], base64.b64decode(m["png"]), bool(m.get("alpha"))) for m in img["mips"]]
                return lambda name: titansmod.texture_chunk(name, mips)
            new_tex = {old: hit_maker(img) for old, img in (t.get("hit_textures") or {}).items() if img and img.get("mips")}
            new_hit, front, back = fxmod.effect_copy(idx, hit, f"_{short}Hit", new_tex, t.get("hit_colour"))
            repl[pkg] = fxmod.add_chunks(repl.get(pkg) or gd.read(pkg), front, back)
            stats["m_DamagerBehaviour.default_hit_effect_entity"] = new_hit
            model_pkg = pkg
        for key, value in stats.items():
            f = fmap.get(key)
            if f is None:
                log(f"warning: {t['name']}: unknown stat {key}")
                continue
            if f["kind"] == "enum" and isinstance(value, dict):
                value = value.get("enum")
            changes[f["pc"]] = (f["kind"], value)
        tags = {}
        for key, tag in (("m_DamageableBehaviour.current_hitpoints_max_number", "m_CottMaxHP"),
                         ("m_ProjectileLauncherBehaviour.num_projectiles_number", "m_CottNumProj")):
            if key in stats and isinstance(stats[key], (int, float)):
                tags[tag] = stats[key]
        script = titansmod.clone(script, actor, t["name"], changes, tags,
                                 sound=titanvoice.names(customtitan.identifier(t))[2] if t.get("custom_rig") else None,
                                 classes=roll.classes(t["custom_rig"]) if t.get("custom_rig") else None)
        if pals:
            pkg = gd.template_package(src)
            cur = repl.get(pkg) or gd.read(pkg)
            repl[pkg] = titansmod.add_palettes(cur, pals)

        refs = list(groups.get(src, []))
        proj = stats.get("m_ProjectileLauncherBehaviour.projectile_gameobject")
        if proj:          # a different projectile: load its template group too
            ptpl = proj.split("_Templates:", 1)[-1]
            ptpl = custom.get(ptpl, ptpl)                      # a custom projectile loads its source's packages
            refs += [r for r in groups.get(ptpl, []) if r not in refs]
        for name in ammo:
            refs.extend(r for r in groups[custom.get(name,name)] if r not in refs)
        new_groups[t["name"]] = refs
        if t.get("custom_rig"):
            log(f"custom Strong species {t['name']}")
            continue
        log(f"titan {t['name']}: copy of {src} with {len(changes)} change(s)"
            + (f", {len(pals)} skin palette(s)" if pals else "") + (", repainted model" if model_pkg else ""))
    for t in launchers:
        ammo = customtitan.launcher_ammo(t["custom_rig"])
        alias = "Weapons:Projectile:"+customtitan.identifier(t)
        script = titansmod.clone(script,ammo[0],alias,{})
        new_groups[alias] = list(dict.fromkeys(r for n in ammo for r in groups[custom.get(n,n)]))
    repl[titansmod.SCRIPT] = titansmod.add_lua_helpers(script, fighttree.HELPERS+(
        customtitan.shot_helpers() if launchers else "")+"".join(customtitan.shot_script(t, {x["name"]: x for x in titans_list}, gd) for t in launchers))
    # fight trees hard-code some species values (HP given on jack, Battler's 3 special shots); make them read the
    # titan's own template values (unchanged for the game's own titans)
    for e in gd.rcf.entries:
        if e.name.lower().endswith(".bfig"):
            path = e.name.replace("\\", "/")
            new, n = fighttree.patch_tree(repl.get(path) or gd.rcf.read(e))
            if n:
                repl[path] = new
    if new_groups:
        gp, n_new, _decl = build.add_template_groups(gp, new_groups, {})
        if n_new:
            raise ValueError("titan load groups needed new package declarations (unexpected)")
        repl["levels/GlobalPackages.p3d"] = gp


# -- Definitive Edition (CrashRecomp) ---------------------------------------------------------------
DE_MODS = os.path.join(DATA, "Export", "de_mods")          # --mods folder used for editor tests
DE_USERDATA = os.path.join(WORKING, "de_userdata")         # editor tests never touch the player's saves
DE_MOD_NAME = "CotTEditor"
DE_GAME = os.path.join(WORKING, "de_game")                 # --game folder for projects with a custom level


DE_EXECUTABLES = ("CrashOTTDE.exe", "CrashRecomp.exe")


def de_exe(de_dir):
    if not de_dir:
        return None
    for n in DE_EXECUTABLES:
        if os.path.isfile(os.path.join(de_dir, n)):
            return os.path.join(de_dir, n)
    return None


def de_builtin_rebase(gd, repl, log=print, de_dir=None):
    """The replacements a Definitive Edition built-in mod (remaster_full) also replaces, rebuilt on its version
    (cotlib/demods.py): otherwise the game reads the mod's file and the editor's change is lost."""
    def read_original(key):
        if "::" in key:
            arc, path = key.split("::", 1)
            return gd.read_archive_original(arc, path)
        return gd.read_original(key)
    if de_dir is None:
        de_dir = get_config().get("de_dir", "")
    out = demods.apply(de_dir, repl, read_original, log)
    # the HD remaster's broken skin palettes (Scorporilla's variant A, Battler's jacked C): rebuilt, into our mod
    out.update(demods.palette_fixes(de_dir, dict(repl, **out), read_original,
                                    os.path.join(WORKING, "de_palette_fixes.json"), log))
    return out


def write_overlay(gd, repl, mods_root, mod_name, log=print, clear=True):
    """Write replacements as a Definitive Edition rcf-overlay mod: <mods_root>/<mod_name>/rcf/<archive>/<entry>.
    The overlay can only replace entries that exist in the archive (its directory is indexed by name hash).
    clear: start from an empty mod folder."""
    out = os.path.join(mods_root, mod_name)
    if clear and os.path.isdir(out):
        shutil.rmtree(out)
    n = 0
    for key, data in repl.items():
        arc, path = key.split("::", 1) if "::" in key else ("default.rcf", key)
        if gd.read_archive(arc, path) is None:
            raise ValueError(f"{arc} has no entry {path}: the Definitive Edition can only replace existing files")
        dst = os.path.join(out, "rcf", arc.rsplit(".", 1)[0], *path.replace("\\", "/").split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(data)
        n += 1
    log(f"wrote {n} file(s) as the Definitive Edition mod {out}")
    return out


_SAFE_VOLUME_WORDS = ("music", "amb")       # volumes that only change sound; any other one may kill/reset/cutscene


def teleport_route(gd, level, pos):
    """Hold points that walk Crash from the level's start room to the room holding `pos`.

    Verified in game (Definitive Edition, L2_E2, 2026-11-26): the game streams the current room plus its
    adjacent rooms (streamgraph). A teleport into one of those works; a teleport into any other room is
    ignored (Crash stays put). So Crash is moved room by room along the adjacency: in each room he is held
    in place until the next room has streamed in. Returns [] when `pos` is already reachable from the start.
    """
    rooms = levelmod.stream_rooms(gd.read(f"levels/{level}/streamgraph.lua") or b"")
    if not rooms:
        return []
    by = {r["name"]: r for r in rooms}
    start = build.level_start_room(gd.read("levels/leveldata.p3d"), level)
    target = levelmod.room_for_point(rooms, pos)
    if start not in by or target not in by or target == start:
        return []
    # shortest chain of rooms, each streamed in by the one before it (current room + its adjacent rooms)
    prev, todo = {start: None}, [start]
    while todo and target not in prev:
        nxt = []
        for r in todo:
            for a in by[r].get("adjacent", []):
                if a in by and a not in prev:
                    prev[a] = r
                    nxt.append(a)
        todo = nxt
    if target not in prev:
        return []
    chain, r = [], prev[target]
    while r is not None and r != start:
        chain.append(r)
        r = prev[r]
    chain.reverse()
    vols = []
    for o in gd.level(level)["objects"]:
        if o.get("kind") != "volume" or any(w in str(o.get("name", "")).lower() for w in _SAFE_VOLUME_WORDS):
            continue
        p = (o.get("position") or {}).get("v")
        s = (o.get("scale") or {}).get("v")
        if p and s:
            rx = max(abs(s[0]), abs(s[2])) if any((o.get("rotation") or {}).get("v") or ()) else None
            ext = (rx or abs(s[0]), abs(s[1]), rx or abs(s[2]))
            vols.append((p, ext))

    def in_volume(q):
        return any(all(abs(q[i] - p[i]) <= ext[i] + 2 for i in range(3)) for p, ext in vols)

    out = []
    for name in chain:
        pts = [pt for hull in by[name]["hulls"] for _n, pt in hull]
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        y = hi[1] - 3                               # high up: clear of the ground and the kill planes
        cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
        cands = [(lo[0] + (hi[0] - lo[0]) * i / 8, y, lo[2] + (hi[2] - lo[2]) * j / 8)
                 for i in range(1, 8) for j in range(1, 8)]
        cands = [q for q in cands if levelmod.room_for_point(rooms, q) == name]
        cands.sort(key=lambda q: (in_volume(q), (q[0] - cx) ** 2 + (q[2] - cz) ** 2))
        if cands:
            out.append([round(v, 3) for v in cands[0]])
    return out


def de_teleport_lua(points, target, settle=30):
    """CRASH_DEV_LUA_FILE text that walks Crash through the hold `points` to `target`.

    Verified in game (L2_E2, 2026-11-26): a room's teleport is accepted as soon as it is in the streamed set,
    but its floor collision keeps changing for about a second after that (Crash first lands, then drops
    through). So once the target room accepts him, he is parked back at the last hold point for `settle`
    steps (0.1 s each) and only then put on the test spot. Without hold points (the start room or a room
    next to it, both loaded since the level began) he goes straight there."""
    pts = ", ".join("{%s}" % ", ".join(f"{v:.3f}" for v in p) for p in [*points, target])
    n = len(points) + 1
    lines = [f"""cott_tp = {{ pts = {{ {pts} }}, i = 0, n = {n}, wait = 0, check = 0, tries = 0 }}
function cott_tp_go(p)
  dev.controller().m_PhysicsBehaviour:Teleport(tovector(p[1], p[2], p[3]))
  local v = dev.player():GetTransformRow(3)
  local dx, dz = v.x - p[1], v.z - p[3]
  return dx * dx + dz * dz < 0.25
end
function cott_tp_step()
  local t = cott_tp
  local goal = t.pts[t.n]
  if t.i >= t.n then
    -- arrived: if he still drops well below the spot in the first 1.5 s, put him back (3 times at most)
    if t.check > 0 then
      t.check = t.check - 1
      local v = dev.player():GetTransformRow(3)
      if v.y < goal[2] - 6 and t.tries < 3 then
        t.tries = t.tries + 1
        cott_tp_go(goal)
        t.check = 15
      end
    end
    return
  end
  if t.wait > 0 then
    t.wait = t.wait - 1
    if t.wait > 0 then
      cott_tp_go(t.pts[t.i])
    else
      cott_tp_go(goal)
      t.i = t.n
      t.check = 15
      devprint("cott teleport: at the test spot")
    end
    return
  end
  if cott_tp_go(t.pts[t.i + 1]) then
    t.i = t.i + 1
    devprint("cott teleport " .. t.i .. "/" .. t.n)
    if t.i >= t.n then
      if t.n > 1 then
        -- the target room just streamed in: wait in the air until its floor has settled
        t.i = t.n - 1
        t.wait = {settle}
        cott_tp_go(t.pts[t.i])
      else
        t.check = 15
      end
    end
  elseif t.i > 0 then
    cott_tp_go(t.pts[t.i])
  end
end
cott_tp_step()"""]
    for k in range(1, 300):                     # every 0.1 s for 30 s (it stops itself once there)
        lines += [f"@gameplay_ready+{k / 10:.1f}", "if cott_tp then cott_tp_step() end"]
    return "\n".join(lines) + "\n"


def de_command(cfg, level=None, test_pos=None, mods_root=DE_MODS, userdata=DE_USERDATA, route=None, game_dir=None):
    """Command line + environment for the Definitive Edition: our mods folder, our userdata (a copy of the
    player's settings, never their saves), and for tests a direct boot into the level (+ teleport for Test Here)."""
    exe = de_exe(cfg.get("de_dir", ""))
    if exe is None:
        raise FileNotFoundError(f"Crash of the Titans Definitive Edition not found in {cfg.get('de_dir')}")
    os.makedirs(mods_root, exist_ok=True)
    if userdata == DE_USERDATA and (cfg.get("use_save100") or os.environ.get("COTT_SAVE100") == "1"):
        userdata = de_save100_userdata(cfg)          # Debug > use the 100% save: its own userdata folder
    if userdata:
        os.makedirs(userdata, exist_ok=True)
        tiers = os.path.join(userdata, "cott_custom_levels.txt")   # editor launches: custom levels not completed yet
        if os.path.exists(tiers):
            os.remove(tiers)
        own = os.path.join(userdata, "settings.toml")
        theirs = os.path.join(cfg["de_dir"], "userdata", "settings.toml")
        if not os.path.exists(own) and os.path.exists(theirs):
            shutil.copy2(theirs, own)                  # same graphics/controls as the player's setup
    args = [exe, "--mods", mods_root]
    rt = LAST_RUNTIME if (LAST_RUNTIME and os.path.isfile(LAST_RUNTIME) and cfg.get("de_custom_runtime", True)) else None
    if rt:                                      # the editor's runtime: the install's data, languages and game files
        args = [rt, "--mods", mods_root] + derun.run_args(cfg["de_dir"])
        if not game_dir:
            args += ["--game", os.path.join(cfg["de_dir"], "game")]
    if game_dir:
        args += ["--game", game_dir]           # a rebuilt archive with new entries (custom level)
    if userdata:
        args += ["--userdata", userdata]
    env = dict(os.environ)
    if level:
        args += ["--skip-intros", "--boot", f"level:{level}"]
        if cfg.get("de_skip_cinematics", True):
            args.append("--skip-cinematics")
    env.pop("CRASH_DEV_TELEPORT", None)
    if test_pos:
        # walk there room by room (teleport_route); a plain CRASH_DEV_TELEPORT only reaches the start's rooms
        script = os.path.join(userdata or mods_root, "cott_teleport.lua")
        with open(script, "w", encoding="utf-8", newline="\n") as f:
            f.write(de_teleport_lua(route or [], test_pos))
        env["CRASH_DEV_LUA_FILE"] = script
    return args, env, os.path.dirname(args[0])


_ROOM_CACHE = {}


def custom_levels(project):
    """The project's custom levels [{"name", "level", "model", "scale", "spawn"} or, from a .cott mod,
    {"name", "level", "room_file", "bounds", "spawn"}]. A project of the first version (one "custom_level" played
    in the SoundTest slot) is converted: the level gets its own id and the slot's edits move to it."""
    old = project.pop("custom_level", None)
    lst = project.setdefault("custom_levels", []) if old or "custom_levels" in project else []
    if old:
        spec = dict(old)
        spec.setdefault("level", customlevel.level_id(spec.get("name"), [c.get("level", "") for c in lst]))
        lst.append(spec)
        L = project.setdefault("levels", {})
        if customlevel.TEMPLATE in L and spec["level"] not in L:
            L[spec["level"]] = L.pop(customlevel.TEMPLATE)
    for spec in lst:
        if not spec.get("level"):
            spec["level"] = customlevel.level_id(spec.get("name"), [c.get("level", "") for c in lst if c is not spec])
        elif len(spec["level"]) > customlevel.MAX_LEVEL_ID:     # too long for the game: shortened, edits move along
            old_id = spec["level"]
            spec["level"] = customlevel.level_id(old_id[len(customlevel.PREFIX):],
                                                 [c.get("level", "") for c in lst if c is not spec])
            L = project.get("levels", {})
            if old_id in L and spec["level"] not in L:
                L[spec["level"]] = L.pop(old_id)
    if "custom_levels" in project and not project["custom_levels"]:
        del project["custom_levels"]
    return lst


def custom_level_names(project):
    return [c["level"] for c in custom_levels(project)]


_MODEL_CACHE = {}


def load_model_file(path, scale=1.0):
    """An imported model (modelimport scene), read again only when the file changes."""
    key = (os.path.abspath(path), os.path.getmtime(path), float(scale))
    if key not in _MODEL_CACHE:
        for k in [k for k in _MODEL_CACHE if k[0] == key[0]]:
            del _MODEL_CACHE[k]
        _MODEL_CACHE[key] = modelimport.load(path, float(scale))
    return _MODEL_CACHE[key]


def placed_models(project, level):
    """The models placed in a level that are built into it (its "added" records of type "model", not props)."""
    return [a for a in project.get("levels", {}).get(level, {}).get("added", [])
            if a["type"] == "model" and not propbuild.is_prop(a)]


def placed_model_props(project, level):
    """The models placed in a level as props (their own object in the game, which can move along a path)."""
    return [a for a in project.get("levels", {}).get(level, {}).get("added", []) if propbuild.is_prop(a)]


def start_key(level):
    """Object key of a custom level's start locator (moved / turned in the editor like any locator)."""
    return f"spawn_normal|locator|{customlevel.start_locator(level)}"


def custom_start(project, spec):
    """(position, yaw in radians) where Crash starts in a custom level: its start locator as moved / turned in the
    editor, else the level settings' start. The game reads the yaw in radians; Crash faces (sin yaw, 0, cos yaw)."""
    t = project.get("levels", {}).get(spec["level"], {}).get("transforms", {}).get(start_key(spec["level"])) or {}
    pos = t.get("position") or spec.get("spawn") or [0.0, 1.0, 0.0]
    yaw = t["rotation"][1] if t.get("rotation") else float(spec.get("spawn_yaw", 0.0))
    return [float(v) for v in pos], float(yaw)


def placed_lights(project, level):
    """The light sources placed in a level ("added" records of type "light"): baked into a custom level's rooms."""
    return [a for a in project.get("levels", {}).get(level, {}).get("added", []) if a["type"] == "light"]


def model_scene(rec, local=False):
    """A placed model in game space: its file's model moved / turned / scaled by the record, around its pivot.
    local: turned and scaled only, its pivot at the origin (a model prop's own space).
    rec["collision"] False: drawn only (every part nocol; collision-only parts dropped)."""
    sc = load_model_file(rec["file"])
    sc = modelimport.transform_scene(sc, [0, 0, 0] if local else rec["position"], rec.get("rotation", [0, 0, 0]),
                                     rec.get("scale", [1, 1, 1]), rec.get("pivot", [0, 0, 0]))
    if rec.get("collision", True) is False:
        sc = {"materials": sc["materials"],
              "meshes": [dict(m, role=modelimport.NOCOL) for m in sc["meshes"]
                         if modelimport.part_role(m) != modelimport.COLONLY]}
    return sc


def model_package(rec):
    """(package bytes, info) of a placed model in game space (textures, shaders, meshes and its collision as a
    room_collision chunk), named apart from everything else by the record's uid. A model from a .cott mod
    comes built ("package_file")."""
    if rec.get("package_file"):
        with open(rec["package_file"], "rb") as f:
            return f.read(), {}
    root, info = roombuild.build_room(model_scene(rec), "cott_m" + re.sub(r"[^a-z0-9]", "", rec["uid"].lower())[:10])
    return p3d.dump(root), info


_PROP_CACHE = {}


def model_prop_package(gd, rec):
    """Package bytes of a model placed as a prop (propbuild.build_package), rebuilt when the file or its look
    changes. A model prop from a .cott mod comes built ("prop_package_file")."""
    if rec.get("prop_package_file"):
        with open(rec["prop_package_file"], "rb") as f:
            return f.read()
    key = (os.path.abspath(rec["file"]), os.path.getmtime(rec["file"]), rec["uid"],
           json.dumps([rec.get(k) for k in ("rotation", "scale", "pivot", "collision")]))
    if key not in _PROP_CACHE:
        _PROP_CACHE[key] = propbuild.build_package(model_scene(rec, local=True), rec["uid"],
                                                   gd.read_original(propbuild.PLATFORM_PACKAGE.replace("\\", "/")))[0]
    return _PROP_CACHE[key]


def build_moving_props(gd, lvl, recs, log=print):
    """A level's moving game props: a platform copy per prop drawing that prop's model (its template's names), its
    package = the prop's own (gd.prop_packages). Returns the template script source to define their templates from,
    or None, and the new templates made (a prop whose model isn't found stands still)."""
    scripts = [gd.read(f"levels/{x}/NonSpawnableTemplateActor.blua") for x in [lvl] + [x for x in gd.levels() if x != lvl]]
    scripts = [luabc.load(d) for d in scripts if d]
    for g in (gd.read("script/NonSpawnableTemplateActor.lua"), gd.read("script/SpawnableTemplateActor.blua")):
        if g:
            scripts.append(luabc.load(g))
    indexes = [(m, luaedit.template_index(m)[0]) for m in scripts]
    items = []
    for rec in recs:
        tpl = rec["template"]
        proto = next((m.protos[ix[tpl]] for m, ix in indexes if tpl in ix), None)
        if proto is None:                                # a spawnable (global) prop: the spawnable script's layout
            try:
                main = luabc.load(gd.read(titansmod.SCRIPT))
                _start, idx = titansmod.find_block(main, tpl)
                proto = main.protos[idx]
            except Exception:
                proto = None
        name, render = propbuild.drawable_of(proto) if proto is not None else (None, None)
        if not name:
            log(f"warning: {lvl}: {rec['name']} ({tpl}) can't move: its model wasn't found")
            continue
        new = propbuild.moving_template_name(rec["uid"])
        pkg = gd.template_package(tpl)
        if pkg:
            gd.prop_packages[new] = pkg
        items.append((new, name, render))
        log(f"{lvl}: {rec['name']} ({tpl}) moves along a path")
    if not items:
        return None, set()
    script = gd.read(f"levels/{propbuild.PLATFORM_LEVEL}/NonSpawnableTemplateActor.blua")
    return propbuild.clone_platform(script, items), {it[0] for it in items}


def build_model_props(gd, lvl, recs, repl, log=print):
    """A level's model props: each one's package (a new archive file) and its template's package for the
    build (gd.prop_packages). Returns the template script source to define their templates from."""
    for rec in recs:
        path = propbuild.package_path(rec["uid"])
        repl[path.replace("\\", "/")] = model_prop_package(gd, rec)
        gd.prop_packages[propbuild.template_name(rec["uid"])] = path
        moving = bool((rec.get("path") or {}).get("points"))
        log(f"{lvl}: model {rec['name']} built as a prop{' (moving)' if moving else ''}")
    script = gd.read(f"levels/{propbuild.PLATFORM_LEVEL}/NonSpawnableTemplateActor.blua")
    return propbuild.template_source(script, [r["uid"] for r in recs])


def model_preview_package(rec):
    """(path, bytes) of the editor's look of a placed model: the model at scale 1 around its pivot."""
    path = rec["file"]
    key = ("preview", os.path.abspath(path), os.path.getmtime(path), tuple(rec.get("pivot", [0, 0, 0])))
    if key not in _ROOM_CACHE:
        sc = modelimport.transform_scene(load_model_file(path), origin=rec.get("pivot", [0, 0, 0]))
        root, _info = roombuild.build_room(sc, "cott_preview", collide=lambda *_: False)
        name = hashlib.sha1(repr(key).encode()).hexdigest()[:12]
        _ROOM_CACHE[key] = (f"editor\\models\\{name}.p3d", p3d.dump(root))
    return _ROOM_CACHE[key]


def model_record(path, position, scale=1.0, collision=True, name=None):
    """A new placed-model record (project levels[L]["added"]) for a model file, standing at `position`."""
    sc = load_model_file(path)
    return {"type": "model", "uid": editops_new_uid(), "name": name or os.path.splitext(os.path.basename(path))[0],
            "file": os.path.abspath(path), "pivot": [round(v, 5) for v in modelimport.pivot(sc)],
            "position": [round(float(v), 4) for v in position], "rotation": [0.0, 0.0, 0.0],
            "scale": [float(scale)] * 3, "collision": bool(collision)}


def editops_new_uid():
    from . import editops
    return editops.new_uid()


def custom_level_rooms(spec, models=(), lights=()):
    """([(room package bytes, footprint box)], info) of a custom level: its model plus the models placed in it,
    split into rooms as needed; rebuilt only when a file or setting changes. A custom level from a .cott mod
    has no model: its built rooms come with the mod ("room_files" + "room_boxes" + "bounds", or the first
    version's single "room_file")."""
    if spec.get("room_files") or spec.get("room_file"):
        files = spec.get("room_files") or [spec["room_file"]]
        boxes = spec.get("room_boxes") or [None] * len(files)
        key = ("room", tuple(os.path.abspath(f) for f in files))
        if key not in _ROOM_CACHE:
            rooms = []
            for f, b in zip(files, boxes):
                with open(f, "rb") as fh:
                    rooms.append((fh.read(), tuple(b) if b else None))
            _ROOM_CACHE[key] = (rooms, {"bounds": spec["bounds"], "rooms": len(rooms)})
        return _ROOM_CACHE[key]
    sig = tuple((m["uid"], os.path.abspath(m["file"]), os.path.getmtime(m["file"]),
                 json.dumps({k: m.get(k) for k in ("position", "rotation", "scale", "pivot", "collision")},
                            sort_keys=True)) for m in models)
    lit = json.dumps([spec.get("lighting") or {}] + [{k: a.get(k) for k in ("position", "color", "strength", "range",
                                                                              "shadows")} for a in lights],
                     sort_keys=True)
    key = ("model", os.path.abspath(spec["model"]), os.path.getmtime(spec["model"]), float(spec.get("scale", 1.0)),
           customlevel.prefix(spec), sig, lit)
    if key not in _ROOM_CACHE:
        for k in [k for k in _ROOM_CACHE if k[:2] == key[:2]]:
            del _ROOM_CACHE[k]                       # an older build of the same model (other settings / lights)
        scene = load_model_file(spec["model"], spec.get("scale", 1.0))
        if models:
            scene = modelimport.merge_scenes([("level", scene)] + [(m["uid"], model_scene(m)) for m in models])
        _ROOM_CACHE[key] = customlevel.build_rooms(spec, scene, lights=list(lights))
    return _ROOM_CACHE[key]


def custom_level_room(spec):
    """(first room's package bytes, info) of a custom level's own model (no placed models)."""
    rooms, info = custom_level_rooms(spec)
    return rooms[0][0], info


SONG_CACHE = os.path.join(WORKING, "songs")      # songs converted to WAV (MP3, FLAC... -> what the game reads)
VGMSTREAM = os.path.join(ROOT, "tools", "vgmstream", "vgmstream-cli.exe")


def song_audio(song):
    """(file the game plays, samples at 48 kHz) of a custom song: WAV / Ogg Vorbis as they are, any other format
    vgmstream reads (MP3, FLAC, M4A...) converted to WAV once (cached by file and change time)."""
    path = song["file"]
    if songs.playable(path):
        return path, songs.samples_48k(path)[0]
    key = hashlib.sha1(f"{os.path.abspath(path)}|{os.path.getmtime(path)}".encode()).hexdigest()[:16]
    out = os.path.join(SONG_CACHE, key + ".wav")
    if not os.path.exists(out):
        os.makedirs(SONG_CACHE, exist_ok=True)
        songs.convert(path, out + ".tmp.wav", VGMSTREAM)
        os.replace(out + ".tmp.wav", out)
    return out, songs.samples_48k(out)[0]


def with_songs(spec):
    """The spec with "_songs": each song's name and length (for its stand-in stream)."""
    if not spec.get("songs"):
        return spec
    return dict(spec, _songs=[dict(sg, _samples=song_audio(sg)[1]) for sg in spec["songs"]])


def write_song_audio(project, mods_root, mod_name, log=print):
    """The custom levels' songs for the Definitive Edition: the audio files + audio/overrides.txt in our mod
    folder (the runtime plays them for the stand-in streams' marker frames)."""
    lines, n = [], 0
    out = os.path.join(mods_root, mod_name, "audio")
    for spec in custom_levels(project):
        for sg in spec.get("songs", []):
            src, _samples = song_audio(sg)
            name = f"{songs.slug(sg['name'])}{os.path.splitext(src)[1].lower()}"
            os.makedirs(out, exist_ok=True)
            shutil.copy2(src, os.path.join(out, name))
            lines.append(songs.overrides_line(sg, name))
            n += 1
    from cotlib import titanvoice
    for name, line in titanvoice.overrides(LAST_VOICE_AUDIO):     # custom titans' WAV voice clips
        os.makedirs(out, exist_ok=True)
        data = next(w for st, w in LAST_VOICE_AUDIO if st.rsplit("\\", 1)[-1] + ".wav" == name)
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        lines.append(line)
        n += 1
    if lines:
        with open(os.path.join(out, "overrides.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# custom songs (Crash of the Titans editor): id, file, stream, channels, rate\n")
            f.write("\n".join(lines) + "\n")
        log(f"{n} custom song / voice clip(s) in {out}")


def custom_level_files(gd, project, with_models=True):
    """(replaced, added) archive files of all the project's custom levels, made from the original files.
    with_models False: the levels' own models only (the editor's view: placed models are drawn as objects)."""
    levels = []
    for spec in custom_levels(project):
        rooms, info = custom_level_rooms(spec, placed_models(project, spec["level"]) if with_models else (),
                                         placed_lights(project, spec["level"]))
        placed = sum(1 for a in project.get("levels", {}).get(spec["level"], {}).get("added", [])
                     if a["type"] == "prop" and a.get("template") == customlevel.SPYBOT_TEMPLATE)
        pos, yaw = custom_start(project, spec)
        levels.append((dict(with_songs(spec), spawn=pos, spawn_yaw=yaw, _spybots_placed=placed), rooms, info["bounds"]))
    if not levels:
        return {}, {}
    return customlevel.files([e.name for e in gd.rcf.entries], gd.read_original,
                             lambda path: gd.read_archive_original("sound1.rcf", path), levels)


def merge_custom_levels(gd, project, repl):
    """Put the custom levels' files into the replacements made by build_replacements. That one read the custom
    level view (apply_custom_level_view), so whatever it wrote already contains the custom levels (e.g. their
    emptied scripts with the project's objects patched in) and is kept. Returns (replacements, new entries):
    files the archive doesn't have yet become new entries."""
    replaced, added = custom_level_files(gd, project)
    patched = {_vkey(k) for k in repl}
    for k, v in {**replaced, **added}.items():
        if _vkey(k) not in patched:
            repl[k] = v
    new = {}
    for k in list(repl):
        if "::" in k:
            arc, path = k.split("::", 1)
            if gd.read_archive_original(arc, path) is None:
                new[k] = repl.pop(k)
        elif gd.rcf.find(k) is None:
            new[k.replace("/", "\\")] = repl.pop(k)
    return repl, new


def new_files(gd, repl):
    """Whether the replacements hold files the game's archive doesn't have (model props' packages, custom levels):
    those need a rebuilt archive (the Definitive Edition's mod overlay only replaces files)."""
    for k in repl:
        if "::" in k:
            arc, path = k.split("::", 1)
            if gd.read_archive_original(arc, path) is None:
                return True
        elif gd.rcf.find(k) is None:
            return True
    return False


def apply_custom_level_view(gd, project):
    """Show the project's custom levels in the editor (virtual files; none = the original game).
    Returns the archive paths whose content changed."""
    replaced, added = custom_level_files(gd, project, with_models=False)
    return gd.set_virtual({**replaced, **added})


DE_RUNTIME_WORK = os.path.join(WORKING, "de_runtime")   # the editor's build of the Definitive Edition runtime
LAST_RUNTIME = None                                     # the built runtime of the last build_de (None: the installed exe)
LAST_VOICE_AUDIO = []                                   # [(stream, wav bytes)] of custom titans' WAV voice clips (last build)


def de_runtime_exe(cfg, log=print):
    """The editor's Definitive Edition runtime (the install's own source + the custom levels' chapter select,
    cotlib/derun.py), built when needed; None when it can't be built here (then the installed exe is used)."""
    if not cfg.get("de_custom_runtime", True):
        return None
    de_dir = cfg.get("de_dir", "")
    try:
        if not derun.available(de_dir):
            return None
        return derun.build(de_dir, DE_RUNTIME_WORK, log=log)
    except Exception as e:  # noqa: BLE001 - the game still runs on the installed exe
        log(f"note: the editor's runtime could not be built, using the installed one: {str(e)[:500]}")
        return None


def write_chapter_select(gd, project, repl, mods_root, mod_name, log=print):
    """The custom levels' chapter select, a copy of the game's episode screen opened with X (the editor's runtime,
    cotlib/hubmenu.py): its data goes into the replacements (Frontend.bfig, the frontend page's pictures, the purple
    doll's texture) and <mod>/cott/custom_levels.txt tells the runtime the levels and their doll blocks."""
    cls = custom_levels(project)
    out = os.path.join(mods_root, mod_name, "cott")
    if os.path.isdir(out):
        shutil.rmtree(out)
    if not cls:
        return repl
    keys = {_vkey(k): k for k in repl}

    def read(path):
        k = keys.get(_vkey(path))
        return repl[k] if k is not None else gd.read_original(path)

    levels = []
    for spec in cls:
        placed = sum(1 for a in project.get("levels", {}).get(spec["level"], {}).get("added", [])
                     if a["type"] == "prop" and a.get("template") == customlevel.SPYBOT_TEMPLATE)
        m, sp, c = customlevel.targets(dict(spec, _spybots_placed=placed))
        pic = None
        if spec.get("picture") and os.path.exists(spec["picture"]):
            with open(spec["picture"], "rb") as f:
                pic = f.read()
        levels.append({"level": spec["level"], "top_line": spec.get("top_line") or customlevel.TOP_LINE, "picture": pic,
                       "minions": m, "spybots": sp, "combo": c})
    files, text = hubmenu.build(read, levels)
    for path, data in files.items():
        repl[keys.get(_vkey(path), path)] = data
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "custom_levels.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    log(f"chapter select: {len(cls)} custom level(s) (X on the episode screen)")
    # the levels' light sources, for the characters (the runtime puts them in the game's light manager)
    rows = []
    for spec in cls:
        for a in placed_lights(project, spec["level"]):
            L = dict(lighting.LIGHT_DEFAULTS, **{k: v for k, v in a.items() if v is not None})
            rows.append("\t".join([spec["level"]] + [f"{float(v):.4f}" for v in
                                                      list(L["position"]) + list(L["color"]) + [L["strength"], L["range"]]]))
    if rows:
        with open(os.path.join(out, "custom_lights.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# custom levels' lights: level, x, y, z, r, g, b, strength, range\n" + "\n".join(rows) + "\n")
        log(f"{len(rows)} light(s) for the characters")
    return repl


def write_cutscenes(project, mods_root, mod_name, log=print):
    """<mod>/cott/cutscenes.txt: the camera points of every cutscene, for the editor's runtime (cotlib.cutscenes)."""
    from cotlib import cutscenes as cutmod
    cuts = [(lvl, c) for lvl, L in project.get("levels", {}).items() for c in L.get("cutscenes", []) if c.get("points")]
    path = os.path.join(mods_root, mod_name, "cott", "cutscenes.txt")
    if not cuts:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(cutmod.runtime_text(cuts, {lvl: L.get("objectives", []) for lvl, L in project.get("levels", {}).items()}))
    log(f"{len(cuts)} cutscene(s) for the runtime")


def write_cameras(gd, project, mods_root, mod_name, log=print):
    """Resolve trigger references after edits and mod merging. Each row is one oriented box and camera pose."""
    from . import editops
    from .gfx import euler_matrix
    import math

    rows = []
    for level, edits in project.get("levels", {}).items():
        if not edits.get("cameras"):
            continue
        boxes = editops.overlay([o for o in gd.level(level)["objects"] if o["kind"] == "volume"],
                                dict(transforms=edits.get("transforms", {}), delete=edits.get("delete", []),
                                     added=[a for a in edits.get("added", []) if a["type"] == "volume"]), gd)
        for cam in edits["cameras"]:
            box = boxes.get(cam["volume"])
            if not box or box["cls"] != "TriggerVolumeBox" or box.get("deleted"):
                raise ValueError(f"{level} / {cam['name']} needs a trigger volume. Reassign it in Cameras.")
            rot = euler_matrix(box["rotation"]["v"] if box.get("rotation") else [0, 0, 0])
            pose = euler_matrix(cam["rotation"])
            half = [abs(v) for v in box["scale"]["v"]]
            values = [*box["position"]["v"], *half, *rot[:3, :3].T.flat,
                      *cam["position"], *pose[:3, 2], *pose[:3, 1]]
            if (cam["mode"] not in ("follow", "stick") or min(half) <= 0 or len(values) != 24
                    or not all(math.isfinite(v) for v in values)):
                raise ValueError(f"{level} / {cam['name']} has an invalid camera or trigger transform.")
            rows.append(f"{level} {cam['mode']} " + " ".join(f"{v:.9g}" for v in values))
    path = os.path.join(mods_root, mod_name, "cott", "cameras.txt")
    if not rows:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    log(f"{len(rows)} gameplay camera(s) for the runtime")


def grind_volumes(project):
    """[(level, record)] of the project's mask grind volumes."""
    return [(lvl, a) for lvl, L in project.get("levels", {}).items() for a in L.get("added", [])
            if a["type"] == "volume" and a.get("role") == "mask_grind"]


def write_grinds(project, mods_root, mod_name, log=print):
    """<mod>/cott/grind.txt: the boxes whose floors force the mask grind, for the editor's runtime (cott/grind.cpp).
    Each row: level, surface (level.GRIND_SURFACES), centre, half size, the box's three axes."""
    from cotlib import level as levelmod
    from .gfx import euler_matrix
    rows = []
    for lvl, a in grind_volumes(project):
        surface = levelmod.GRIND_SURFACES[a.get("surface") or levelmod.GRIND_DEFAULT][1]
        values = [*a["position"], *(abs(v) for v in a["scale"]), *euler_matrix(a["rotation"])[:3, :3].T.flat]
        rows.append(f"{lvl} {surface} " + " ".join(f"{v:.9g}" for v in values))
    path = os.path.join(mods_root, mod_name, "cott", "grind.txt")
    if not rows:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    log(f"{len(rows)} mask grind zone(s) for the runtime")


def crowded_levels(gd, project, repl):
    """[(level, locators)] of the edited levels with more locators than the installed game has room for: they need the
    editor's runtime."""
    counts = [(lvl, levelmod.locator_count(lambda p: repl.get(p) or gd.read(p), lvl)) for lvl in project.get("levels", {})]
    return [(lvl, n) for lvl, n in counts if n > levelmod.STOCK_LOCATORS]


def build_de(gd, project, mods_root, mod_name, game_dir, log=print, test_level=None, *, de_dir=None):
    """Definitive Edition build (editor tests and the mod launcher): the edits as an rcf-overlay mod, or, with
    custom levels (new archive entries the overlay can't add), a rebuilt archive in `game_dir` to run with --game.
    Returns game_dir when the game must be started with --game, else None."""
    cfg = get_config()
    if de_dir is not None:
        cfg["de_dir"] = de_dir
    custom = custom_levels(project)
    if custom:
        apply_custom_level_view(gd, project)     # the project's objects go into the custom levels' scripts
    repl = build_replacements(gd, project, None, log)
    from cotlib import customtitan
    species_data = customtitan.compile_species(gd, project, repl)
    for warning in customtitan.WARNINGS if species_data else ():
        log("WARNING " + warning)
    def write_species():
        if species_data:
            from pathlib import Path
            path = Path(mods_root, mod_name, "cott", "species.txt")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(species_data, encoding="ascii")
            combos,light = [],[]
            for titan in project["titans"]:
                cfg = titan.get("custom_rig")
                if not cfg:
                    continue
                if "Jump" in cfg["actions"]:
                    import copy
                    from cotlib import titansize
                    cfg = copy.deepcopy(cfg)
                    titansize.defaults(cfg)
                    customtitan.upgrade(cfg,titansize.load(cfg))
                key = customtitan.identifier(titan)
                buttons = "".join({"West":"W", "North":"N"}[s["button"]] for s in cfg["combo"])
                if not buttons:
                    raise ValueError("A combo needs at least one attack.")
                waits = " ".join(str(round(s.get("wait",0)*1000)) for s in cfg["combo"])
                walking = bool(customtitan.walking_windows(cfg))
                beam_ms = round(customtitan.beam_start(cfg)*1000/30)
                special_ms = round(customtitan.duration(cfg,"Special")*1000/30)
                slow_mo = 0 if cfg.get("slow_mo_jack",True) else 1      # runtime: 1 = never the slow-motion jack
                # Runtime: each step's timeline in ms, to end steps 2+ (their native "done" never fires).
                steps = " ".join(str(round(customtitan.duration(cfg,f"Swipe {i}")*1000/30))
                                 for i in range(1,len(cfg["combo"])+1))
                # Runtime: when to end the guard attack, in ms (0 = none): its native "done" never fires. Two
                # frames before the clip's last frame - the node leaves on the next game tick, and any later
                # the clip wraps to its first pose for a few frames (a visible flash).
                from cotlib import actiontracks
                guard_ms = (max(1,round((customtitan.duration(cfg,"Guard")-3)*1000/30))
                            if "Guard" in actiontracks.actions(cfg) else 0)
                combos.append(f"{key} {buttons} {int(cfg.get('infinite',False))} {waits} {int(walking)} {special_ms} {beam_ms} {slow_mo} {steps} {guard_ms}\n")
                light.append(key+"".join(f" {end:.2f} {go_on:.2f}" for end,go_on in customtitan.light_exits(cfg))+"\n")
                path.with_name(key+".tut").write_bytes(customtitan.tutorial(cfg["tutorial"]))
            path.with_name("combos.txt").write_text("".join(combos), encoding="ascii")
            path.with_name("light.txt").write_text("".join(light), encoding="ascii")
            from cotlib import titansize
            path.with_name("stars.txt").write_text("".join(
                "%s %.4g %.4g\n" % (customtitan.identifier(t), *titansize.star_row(t["custom_rig"]))
                for t in project["titans"] if t.get("custom_rig")), encoding="ascii")
            path.with_name("lockon.txt").write_text(customtitan.lockon_text(project), encoding="ascii")
            from cotlib import roll, behavior
            path.with_name("behavior.txt").write_text(behavior.runtime_text(project, customtitan.identifier), encoding="ascii")
            if any(behavior.uses(t["custom_rig"], "detect") for t in project["titans"] if t.get("custom_rig")):
                def tree(name):         # as the game loads it: with this project's changes
                    return next((repl[k] for k in repl if k.replace("\\", "/").lower() == name), None) or gd.read(name)
                path.with_name("moves.txt").write_text(behavior.moves_text(tree), encoding="ascii")
            path.with_name("roll.txt").write_text(roll.runtime_text(project, customtitan.identifier), encoding="ascii")
    global LAST_RUNTIME
    has_cameras = any(L.get("cameras") for L in project.get("levels", {}).values())
    has_grinds = bool(grind_volumes(project))
    crowded = crowded_levels(gd, project, repl)

    def check_crowded():
        if crowded and not LAST_RUNTIME:
            raise RuntimeError("; ".join(f"{lvl} has {n} locators" for lvl, n in crowded)
                               + f": more than {levelmod.STOCK_LOCATORS} require the editor's Definitive Edition runtime.")
    if not custom and not new_files(gd, repl):
        repl.update(de_builtin_rebase(gd, repl, log, cfg["de_dir"]))
        write_overlay(gd, repl, mods_root, mod_name, log)
        write_chapter_select(gd, project, repl, mods_root, mod_name, log)   # clears <mod>/cott
        write_cutscenes(project, mods_root, mod_name, log)
        write_cameras(gd, project, mods_root, mod_name, log)
        write_grinds(project, mods_root, mod_name, log)
        write_species()
        has_cuts = any(L.get("cutscenes") for L in project.get("levels", {}).values())
        LAST_RUNTIME = de_runtime_exe(cfg, log) if has_cuts or has_cameras or has_grinds or species_data or crowded else None
        check_crowded()
        if species_data and not LAST_RUNTIME:
            raise RuntimeError("Custom species require the editor's Definitive Edition runtime.")
        if has_cameras and not LAST_RUNTIME:
            raise RuntimeError("Gameplay cameras require the editor's Definitive Edition runtime.")
        if has_grinds and not LAST_RUNTIME:
            raise RuntimeError("Mask grind zones require the editor's Definitive Edition runtime.")
        return None
    repl, added = merge_custom_levels(gd, project, repl)
    write_overlay(gd, {}, mods_root, mod_name, log=lambda s: None)     # everything is in the archive
    write_song_audio(project, mods_root, mod_name, log)
    repl = write_chapter_select(gd, project, repl, mods_root, mod_name, log)
    write_cutscenes(project, mods_root, mod_name, log)
    write_cameras(gd, project, mods_root, mod_name, log)
    write_grinds(project, mods_root, mod_name, log)
    write_species()
    # files the Definitive Edition's own mods (HD remaster) also replace: rebuilt on theirs, in our mod (it wins)
    rebased = de_builtin_rebase(gd, repl, log, cfg["de_dir"])
    repl.update(rebased)
    write_overlay(gd, rebased, mods_root, mod_name, log=lambda s: None, clear=False)
    LAST_RUNTIME = de_runtime_exe(cfg, log)
    check_crowded()
    if species_data and not LAST_RUNTIME:
        raise RuntimeError("Custom species require the editor's Definitive Edition runtime.")
    if has_cameras and not LAST_RUNTIME:
        raise RuntimeError("Gameplay cameras require the editor's Definitive Edition runtime.")
    if has_grinds and not LAST_RUNTIME:
        raise RuntimeError("Mask grind zones require the editor's Definitive Edition runtime.")
    build.export(gd.root, game_dir, repl, log=lambda s: None, additions=added)
    log(f"{'custom level(s) ' + ', '.join(c['name'] for c in custom) if custom else 'new files (model props)'}: "
        f"built {game_dir} ({len(repl)} replaced, {len(added)} new file(s))")
    return game_dir


def export(gd, project, test=None, log=print, game_dir=None, test_level=None):
    """Writes the test build. Returns the folder to run with --game (custom levels need a rebuilt archive with
    new entries, which the Definitive Edition's mod overlay can't add), or None when the overlay is enough."""
    if game_dir is None:
        # the Definitive Edition starts at the test marker by teleport, so leveldata stays untouched
        return build_de(gd, project, DE_MODS, DE_MOD_NAME, DE_GAME, log, test_level=test_level)
    if any(t.get("custom_rig") for t in project.get("titans", [])):
        raise ValueError("Custom species cannot be exported to a standalone game folder.")
    if any(L.get("cameras") for L in project.get("levels", {}).values()):
        log("Gameplay cameras require Definitive Edition and are omitted from this game folder export.")
    if grind_volumes(project):
        log("Mask grind zones require Definitive Edition and do nothing in this game folder export.")
    custom = custom_levels(project)
    if custom:
        apply_custom_level_view(gd, project)
    repl = build_replacements(gd, project, test, log)
    for lvl, n in crowded_levels(gd, project, repl):
        log(f"warning: {lvl} has {n} locators: more than {levelmod.STOCK_LOCATORS} crash the game without the editor's runtime.")
    added = None
    if custom or new_files(gd, repl):
        repl, added = merge_custom_levels(gd, project, repl)
    build.export(gd.root, game_dir, repl, log=lambda s: None, additions=added)
    log(f"exported {len(repl)} modified file(s) to {game_dir}")
    return game_dir


# -------------------------------------------------------------------------------------------------
# .cott mods
#
# A .cott file is a zip:
#   mod.json    {"format": 1, "name", "author", "description", "version", "created", "target": {...}}
#   edits.json  {"levels": {<level>: {"transforms": {...}, "replace": {...}, "added": [...]}}}
# Edits are stored semantically (which object, which value), not as patched files, so several mods that
# touch the same level script can be combined by the mod launcher and re-applied to the original data.

import zipfile  # noqa: E402

MOD_FORMAT = 1
TARGET = {"game": "Crash of the Titans", "platform": "Xbox 360", "title_id": "565507E4",
          "default_xex_sha256": "e76824b242c6c628738c373bdf052d456945d8e343eb934100617fd423e86373"}


def strip_project(project):
    """Only the parts of a project that change game data (drops empty levels)."""
    cls = custom_levels(project)
    out = {"levels": {}}
    for lvl, L in project.get("levels", {}).items():
        keep = {k: L[k] for k in ("transforms", "replace", "added", "level_locators", "encounters", "objectives",
                                    "delete", "groups", "regroup", "cutscenes", "cameras")
                if L.get(k)}
        if keep:
            out["levels"][lvl] = keep
    if project.get("titans"):
        out["titans"] = project["titans"]
    if cls:
        out["custom_levels"] = [{k: c[k] for k in ("name", "level", "spawn", "bounds", "room_file", "room_files",
                                                   "room_boxes", "model", "scale", "sky", "sky_image", "lighting",
                                                   "sky_turn", "songs", "picture",
                                                   "music", "music_cue", "title", "top_line", "minions", "spybots",
                                                   "combo") if k in c} for c in cls]
    return out


MOD_ROOMS = os.path.join(WORKING, "mod_rooms")  # where read_mod unpacks custom levels' rooms


def write_mod(path, meta, project, gd=None):
    """A .cott zip: mod.json, edits.json and, per custom level, its built room (custom_levels/<level>.p3d, made
    from the author's model, so players need no model files). Models placed as props go along built too
    (models/<uid>_prop.p3d; building one reads the game's platform from `gd`)."""
    edits = copy.deepcopy(strip_project(project))    # the records below change for the mod only, not in the open project
    rooms = {}
    for i, c in enumerate(edits.get("custom_levels", [])):
        rlist, rinfo = custom_level_rooms(c, placed_models(project, c["level"]), placed_lights(project, c["level"]))
        names = []
        for k, (room, _box) in enumerate(rlist, 1):
            name = f"custom_levels/{c['level']}.p3d" if k == 1 else f"custom_levels/{c['level']}_R{k}.p3d"
            rooms[name] = room
            names.append(name)
        spawn, yaw = custom_start(project, c)
        edits["custom_levels"][i] = {"name": c["name"], "level": c["level"], "spawn": spawn, "spawn_yaw": yaw,
                                     "bounds": [list(map(float, v)) for v in rinfo["bounds"]], "room": names[0],
                                     **({"rooms": names, "room_boxes": [list(map(float, b)) for _r, b in rlist]}
                                        if len(rlist) > 1 else {}),
                                     **{k: c[k] for k in ("music", "music_cue", "title", "top_line", "minions",
                                                          "spybots", "combo", "sky", "sky_turn") if k in c}}
        for k, sg in enumerate(c.get("songs", [])):  # songs go along as their audio files (as the game plays them)
            src, _n = song_audio(sg)
            name = f"custom_levels/{c['level']}_song{k}{os.path.splitext(src)[1].lower()}"
            with open(src, "rb") as f:
                rooms[name] = f.read()
            edits["custom_levels"][i].setdefault("songs", []).append({"name": sg["name"], "song_file": name})
        if c.get("picture") and os.path.exists(c["picture"]):   # the chapter select's picture
            ext = os.path.splitext(c["picture"])[1].lower() or ".png"
            name = f"custom_levels/{c['level']}_picture{ext}"
            with open(c["picture"], "rb") as f:
                rooms[name] = f.read()
            edits["custom_levels"][i]["picture_file"] = name
        if c.get("sky_image"):                       # a custom sky goes along as its image
            ext = os.path.splitext(c["sky_image"])[1].lower() or ".png"
            name = f"custom_levels/{c['level']}_sky{ext}"
            with open(c["sky_image"], "rb") as f:
                rooms[name] = f.read()
            edits["custom_levels"][i]["sky_image_file"] = name
        L = edits["levels"].get(c["level"])
        if L and L.get("added"):                     # placed models are inside the built rooms now; the lights are
            # baked into them too, but stay in the list: the runtime lights the characters with them
            L["added"] = [a for a in L["added"] if a["type"] != "model" or propbuild.is_prop(a)]
    for lvl, L in edits["levels"].items():           # story levels: each placed model goes along built
        for a in L.get("added", []):
            if propbuild.is_prop(a):                 # model props (any level): their prop package
                if not a.get("prop_package"):
                    gd = gd or GameData()
                    a["prop_package"] = f"models/{a['uid']}_prop.p3d"
                    rooms[a["prop_package"]] = model_prop_package(gd, a)
                a.pop("file", None)
                a.pop("prop_package_file", None)
                continue
            if a["type"] == "model" and not a.get("package"):
                data, _info = model_package(a)
                a["package"] = f"models/{a['uid']}.p3d"
                rooms[a["package"]] = data
                a.pop("file", None)
    info = {"format": MOD_FORMAT, "name": meta["name"].strip(), "author": meta.get("author", "").strip(),
            "description": meta.get("description", "").strip(), "version": meta.get("version", "1.0").strip(),
            "created": _dt.datetime.now().isoformat(timespec="seconds"), "target": TARGET,
            "levels": sorted(edits["levels"]), "titans": [t["name"] for t in edits.get("titans", [])]}
    if edits.get("custom_levels"):
        info["custom_levels"] = [c["name"] for c in edits["custom_levels"]]
    tmp = path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mod.json", json.dumps(info, indent=1))
        z.writestr("edits.json", json.dumps(edits, indent=1))
        for name, room in rooms.items():
            z.writestr(name, room)
    os.replace(tmp, path)
    return info


def read_mod(path, rooms_dir=None):
    """(mod.json, edits). Custom levels' rooms are unpacked to `rooms_dir` (default MOD_ROOMS) and referenced by
    their spec's "room_file"."""
    import hashlib
    with zipfile.ZipFile(path) as z:
        info = json.loads(z.read("mod.json"))
        edits = json.loads(z.read("edits.json"))
        if edits.get("custom_level"):               # first version: one level, in custom_level/room.p3d
            edits.setdefault("custom_levels", []).append(edits.pop("custom_level"))
        def unpack(name, ext=".p3d"):
            data = z.read(name)
            d = rooms_dir or MOD_ROOMS
            os.makedirs(d, exist_ok=True)
            out = os.path.join(d, hashlib.sha1(data).hexdigest()[:16] + ext)
            if not os.path.exists(out):
                with open(out, "wb") as f:
                    f.write(data)
            return out
        for c in edits.get("custom_levels", []):
            if c.get("rooms"):
                c["room_files"] = [unpack(n) for n in c["rooms"]]
            elif c.get("room"):
                c["room_file"] = unpack(c["room"])
            for sg in c.get("songs", []):
                if sg.get("song_file"):
                    sg["file"] = unpack(sg["song_file"], os.path.splitext(sg["song_file"])[1])
            if c.get("picture_file"):
                c["picture"] = unpack(c["picture_file"], os.path.splitext(c["picture_file"])[1])
            if c.get("sky_image_file"):
                c["sky_image"] = unpack(c["sky_image_file"], os.path.splitext(c["sky_image_file"])[1])
        for L in edits.get("levels", {}).values():
            for a in L.get("added", []):
                if a["type"] == "model" and a.get("package"):
                    a["package_file"] = unpack(a["package"])
                if a["type"] == "model" and a.get("prop_package"):
                    a["prop_package_file"] = unpack(a["prop_package"])
    if info.get("format", 0) > MOD_FORMAT:
        raise ValueError(f"{os.path.basename(path)} needs a newer mod launcher (format {info['format']})")
    custom_levels(edits)                            # ids for levels that have none, old slot edits moved
    return info, edits


def merge_projects(projects):
    """Combine several mods' edits in load order. Later mods win when they change the same value of the same
    object; added objects from every mod are kept (their names carry unique ids)."""
    out = {"levels": {}}
    for pr in projects:
        for c in custom_levels(pr):             # custom levels: by level id, later mods win
            out["custom_levels"] = [x for x in out.get("custom_levels", []) if x["level"] != c["level"]] + [c]
        for t in pr.get("titans", []):          # custom titans: by name, later mods win
            out["titans"] = [x for x in out.get("titans", []) if x["name"] != t["name"]] + [t]
        for lvl, L in pr.get("levels", {}).items():
            M = out["levels"].setdefault(lvl, {"transforms": {}, "replace": {}, "added": [], "level_locators": {}})
            for key, fields in L.get("transforms", {}).items():
                M["transforms"].setdefault(key, {}).update(fields)
            M["replace"].update(L.get("replace", {}))
            M["level_locators"].update(L.get("level_locators", {}))
            uids = {a["uid"] for a in M["added"]}
            M["added"].extend(a for a in L.get("added", []) if a["uid"] not in uids)
            for key in L.get("delete", []):
                if key not in M.setdefault("delete", []):
                    M["delete"].append(key)
            M.setdefault("regroup", {}).update(L.get("regroup", {}))
            for g, members in L.get("groups", {}).items():
                tgt = M.setdefault("groups", {}).setdefault(g, {"props": []})
                tgt["props"] += [x for x in members.get("props", []) if x not in tgt["props"]]
            for k in ("encounters", "objectives", "cutscenes", "cameras"):
                have = {x["uid"] for x in M.get(k, [])}
                new = [x for x in L.get(k, []) if x["uid"] not in have]
                if new:
                    M.setdefault(k, []).extend(new)
    return out


# The 100% save that comes with the editor (every episode unlocked, episode 20 included): <slot>/<slot> + .header
BUNDLED_SAVE100 = os.path.join(ROOT, "Data", "Saves", "100percent")


def save100_source(cfg):
    """"bundled" (the editor's own 100% save) unless a save package was chosen (Debug > Choose 100% save file…)."""
    return "package" if cfg.get("save100_custom") else "bundled"


def save100_root(cfg, userdata=None):
    """Save folder holding the 100% save (MojoRecomp layout <slot name>/<slot name>), made once in
    Data/Working/mojorecomp/saves_100: a copy of the editor's bundled 100% save, or unpacked from the chosen save
    package (an Xbox 360 STFS 'CON' file). The originals and the normal test saves are never written to."""
    root = os.path.join(userdata or SAVE_CACHE, "saves_100")
    if os.path.isdir(root) and os.listdir(root):
        return root
    if save100_source(cfg) == "bundled" and os.path.isdir(BUNDLED_SAVE100):
        shutil.copytree(BUNDLED_SAVE100, root, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.header"))
        return root
    pkg = cfg.get("save100_package") or ""
    if not os.path.isfile(pkg):
        raise FileNotFoundError(f"100% save package not found: {pkg}")
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import stfs
    p = stfs.Stfs(open(pkg, "rb").read())
    for f in p.files():
        if f["dir"]:
            continue
        d = os.path.join(root, f["name"])          # MojoRecomp layout: <slot name>/<slot name>
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f["name"]), "wb") as o:
            o.write(p.read(f))
    return root


DE_SAVE_XUID, DE_TITLE_ID, DE_SAVED_GAME = "B13EBABEBABEBABE", "565507E4", "00000001"


def de_save100_userdata(cfg):
    """Definitive Edition userdata for tests with the 100% save: Data/Working/de_userdata_100 with the save package
    unpacked as the runtime keeps saves (content/<local XUID>/<title id>/00000001/<save file name>/<files>; the
    .header next to it is optional, the folder name then names the save), and the player's settings. Made once;
    the normal test userdata (and its saves) and the save package are never touched."""
    ud = DE_USERDATA + "_100"
    saves = os.path.join(ud, "content", DE_SAVE_XUID, DE_TITLE_ID, DE_SAVED_GAME)
    if not (os.path.isdir(saves) and os.listdir(saves)):
        os.makedirs(saves, exist_ok=True)
        if save100_source(cfg) == "bundled" and os.path.isdir(BUNDLED_SAVE100):
            shutil.copytree(BUNDLED_SAVE100, saves, dirs_exist_ok=True)     # the save + its .header
        else:
            src = save100_root(cfg)                  # <slot name>/<slot name>, unpacked from the package
            for slot in os.listdir(src):
                shutil.copytree(os.path.join(src, slot), os.path.join(saves, slot), dirs_exist_ok=True)
    for name in ("settings.toml",):                  # same graphics / controls as the normal tests
        own, theirs = os.path.join(ud, name), os.path.join(DE_USERDATA, name)
        if not os.path.exists(own) and os.path.exists(theirs):
            shutil.copy2(theirs, own)
    return ud


def launch(level=None, test_pos=None, gd=None, game_dir=None, log=print):
    cfg = get_config()
    route = teleport_route(gd, level, test_pos) if (gd and level and test_pos) else None
    args, env, cwd = de_command(cfg, level, test_pos, route=route, game_dir=game_dir)
    options = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL)
    if level:
        # Keep the last two F5 logs, even if the game exits before gameplay.
        path = os.path.join(WORKING, "level_test.log")
        try:
            if os.path.isfile(path):
                os.replace(path, os.path.join(WORKING, "level_test_previous.log"))
            stream = open(path, "wb")
        except OSError as exc:
            log(f"Could not open level test log ({exc})")
        else:
            with stream:
                header = (f"{_dt.datetime.now().isoformat()} level={level} "
                          f"archive={'rebuilt' if game_dir else 'base'} "
                          f"profile={os.path.basename(args[args.index('--userdata')+1])} "
                          f"runtime={os.path.basename(args[0])} teleport={bool(test_pos)}\n")
                stream.write(header.encode("utf-8"))
                stream.flush()
                p = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT, **options)
            log(f"Level test log saved to {path}")
            return p.pid, args
    p = subprocess.Popen(args, **options)
    return p.pid, args
