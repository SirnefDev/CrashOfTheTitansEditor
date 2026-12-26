"""The editor's build of the Definitive Edition runtime (CrashRecomp, MIT-licensed): the player's own install's source
with the editor's additions, built with the install's own toolchain into Data/Working/de_runtime/build.

Nothing of the install is changed. The runtime's source (runtime/, CMakeLists.txt) is copied into
Data/Working/de_runtime/src; its other folders (the recompiled game code, data, languages, third-party) are directory
junctions to the install. The game's recompiled library is the install's own (CRASH_PPC_PREBUILT=build/libCrashPPC.a),
so only the runtime is compiled (about 40 s). The result runs the player's game files through --game / --data /
--languages, like the installed exe.

The additions (tools/de_runtime/): cott/custom_levels.* (X on the episode screen: a copy of it for the custom levels),
cott/projectiles.* (custom titans' projectile steering: a Teleport hook, no anchor needed),
cott/behavior.* (custom titans' behavior graphs instead of the game's decision trees)
and one-line hooks into the runtime's files next to its own screens (PATCHES). A Definitive Edition update that moves
an anchor makes the build stop with a clear message instead of guessing.
"""
import hashlib
import os
import shutil
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ADDITIONS = os.path.join(ROOT, "tools", "de_runtime")
JUNCTIONS = ("config", "generated", "thirdparty", "data", "languages", "launcher", "private", "patches", "tools", "licencas")
INCLUDE = '#include "../cott/custom_levels.h"\n#include "../cott/custom_lights.h"\n#include "../cott/cutscenes.h"'

# file (relative to runtime/) -> [(anchor, text inserted after it)]; "" anchor = after the first #include
PATCHES = {
    "audio/audio_output.cpp": [
        ("", '#include "../cott/species.h"'),
        ("                in[c][i] = LoadBEFloat(samples + (c * FRAME_SAMPLES + i) * 4) * master;\n",
         "        cott::species::Mix(in[0], in[1], FRAME_SAMPLES, master);\n"),
    ],
    "settings/frontend_hooks.cpp": [
        ("", INCLUDE),
        ("        discord::NoteFrontendNode(node);                 // Discord Rich Presence: main menu / HUB\n",
         "        cott::custom_levels::NoteFrontendNode(node);     // the custom levels' chapter select\n"
         "        cott::custom_lights::NoteFrontendNode(node);     // custom levels' lights: in a level or not\n"
         "        cott::cutscenes::NoteFrontendNode(node);         // custom cutscenes: in a level or not\n"),
        ("        exit = mp::menu::OverrideExit(ctx, base, tree, node, exit);  // MULTIPLAYER: host / client flows\n",
         "    if (t_conditionDepth == 1)\n"
         "        exit = cott::custom_levels::OverrideExit(ctx, base, tree, node, exit);  // custom levels: replay / stats\n"),
    ],
    "kernel/xam_input_imports.cpp": [
        ("", INCLUDE),
        ("            achievements::FilterGameInput(state.Gamepad, poll);\n",
         "            cott::custom_levels::FilterGameInput(state.Gamepad, poll);  // X at the HUB: custom levels\n"),
    ],
    "dev/dev_tools.cpp": [
        ("", INCLUDE),
        ("    dev::cheat_menu::RunPending(saved, base);\n", "    cott::custom_levels::RunPending(saved, base);\n"
                                                         "    cott::custom_lights::RunPending(saved, base);\n"
                                                         "    cott::cutscenes::RunPending(saved, base);\n"),
    ],
    "dev/dev_cheats.cpp": [
        ("", '#include "../cott/behavior.h"'),
        ("    if (!dev::AiDisabled())\n        __imp__sub_82097E68(ctx, base);\n",
         "@@REPLACE     if (!dev::AiDisabled())\n    {\n        PPCContext saved = ctx;\n        __imp__sub_82097E68(ctx, base);\n"
         "        cott::behavior::Update(saved, base, saved.r3.u32, float(saved.f1.f64));  // custom titans' graphs\n    }\n"),
    ],
    "camera/free_camera.cpp": [
        ("", INCLUDE),
        ('        const char* reason = "";\n',
         '        if (!scriptCameras && !cinematics && ValidGuest(view) && g.tick - g.playerSeenTick <= 300 && PlayerValid())\n'
         '        {\n'
         '            Vec3 p = PlayerPosition();\n'
         '            if (cott::gameplay::Camera(view, p.x, p.y, p.z))\n'
         '            {\n'
         '                g.weight = 0;\n'
         '                g.engaged = g_active = false;\n'
         '                TakeMouse(false);\n'
         '                return;\n'
         '            }\n'
         '        }\n'),
        ("    if (phase == 3)\n        Update(ctx, base, self, dt);\n",
         "@@REPLACE     if (phase == 3)\n    {\n        Update(ctx, base, self, dt);\n"
         "        cott::cutscenes::Camera(ctx, base, dt);  // custom cutscenes drive the camera\n    }\n"),
    ],
}


class RuntimeError_(Exception):
    pass


def install_root(de_dir):
    return os.path.join(de_dir, "CrashRecomp")


def toolchain(de_dir):
    return os.path.join(install_root(de_dir), "toolchain")


def available(de_dir):
    """Whether this install can build the runtime (its source, toolchain and the prebuilt game library)."""
    r = install_root(de_dir)
    return all(os.path.exists(os.path.join(r, p)) for p in ("CMakeLists.txt", "runtime", "toolchain/llvm-mingw/bin/clang++.exe",
                                                            "toolchain/ninja/ninja.exe", "build/libCrashPPC.a"))


def _fingerprint(de_dir):
    """Changes when the install's runtime or our additions change (then the build is redone)."""
    h = hashlib.sha1()
    r = install_root(de_dir)
    for base in (os.path.join(r, "runtime"), ADDITIONS):
        for d, _dirs, files in sorted(os.walk(base)):
            for f in sorted(files):
                p = os.path.join(d, f)
                st = os.stat(p)
                h.update(f"{os.path.relpath(p, base)}|{st.st_size}|{int(st.st_mtime)}".encode())
    for f in ("CMakeLists.txt", "build/libCrashPPC.a"):
        st = os.stat(os.path.join(r, f))
        h.update(f"{f}|{st.st_size}|{int(st.st_mtime)}".encode())
    with open(__file__, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def _junction(link, target):
    if os.path.lexists(link):
        return
    subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True, capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def apply_patches(runtime_dir):
    """Our additions into a copy of runtime/: cott/ and the hooks. Raises if an anchor isn't found."""
    shutil.copytree(os.path.join(ADDITIONS, "cott"), os.path.join(runtime_dir, "cott"), dirs_exist_ok=True)
    for rel, edits in PATCHES.items():
        path = os.path.join(runtime_dir, *rel.split("/"))
        with open(path, encoding="utf-8") as f:
            s = f.read()
        for anchor, text in edits:
            if anchor == "":
                i = s.find("#include \"")
                j = s.find("\n", i) + 1
                s = s[:j] + text + "\n" + s[j:]
                continue
            if s.count(anchor) != 1:
                raise RuntimeError_(f"{rel}: the Definitive Edition changed ({s.count(anchor)} matches for "
                                    f"{anchor.strip()[:60]!r}); the editor's runtime additions need an update")
            if text.startswith("@@REPLACE "):
                s = s.replace(anchor, text[len("@@REPLACE "):])
            else:
                s = s.replace(anchor, anchor + text)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(s)


def build(de_dir, work, log=print, force=False):
    """The patched runtime: Data/Working/de_runtime/build/CrashRecomp.exe, rebuilt only when needed. Returns its path."""
    r = install_root(de_dir)
    src, bld = os.path.join(work, "src"), os.path.join(work, "build")
    exe = os.path.join(bld, "CrashRecomp.exe")
    stamp = os.path.join(work, "stamp.txt")
    fp = _fingerprint(de_dir)
    if not force and os.path.exists(exe) and os.path.exists(stamp) and open(stamp).read() == fp:
        return exe
    if not available(de_dir):
        raise RuntimeError_("this Definitive Edition install has no source / toolchain to build the runtime with")
    log("building the editor's Definitive Edition runtime (about a minute)…")
    os.makedirs(src, exist_ok=True)
    if os.path.isdir(os.path.join(src, "runtime")):
        shutil.rmtree(os.path.join(src, "runtime"))
    shutil.copytree(os.path.join(r, "runtime"), os.path.join(src, "runtime"))
    for f in ("CMakeLists.txt", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        if os.path.exists(os.path.join(r, f)):
            shutil.copy2(os.path.join(r, f), os.path.join(src, f))
    for d in JUNCTIONS:
        if os.path.isdir(os.path.join(r, d)):
            _junction(os.path.join(src, d), os.path.join(r, d))
    apply_patches(os.path.join(src, "runtime"))
    tc = toolchain(de_dir).replace("\\", "/")
    env = dict(os.environ, PATH=os.pathsep.join([f"{tc}/llvm-mingw/bin", f"{tc}/ninja", f"{tc}/cmake/bin", os.environ.get("PATH", "")]))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    os.makedirs(bld, exist_ok=True)
    if not os.path.exists(os.path.join(bld, "build.ninja")):
        cfg = subprocess.run([f"{tc}/cmake/bin/cmake.exe", "-S", src.replace("\\", "/"), "-B", bld.replace("\\", "/"), "-G", "Ninja",
                              "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_C_COMPILER={tc}/llvm-mingw/bin/clang.exe",
                              f"-DCMAKE_CXX_COMPILER={tc}/llvm-mingw/bin/clang++.exe", f"-DCMAKE_RC_COMPILER={tc}/llvm-mingw/bin/windres.exe",
                              f"-DCMAKE_MAKE_PROGRAM={tc}/ninja/ninja.exe",
                              f"-DCRASH_PPC_PREBUILT={r.replace(chr(92), '/')}/build/libCrashPPC.a"],
                             env=env, capture_output=True, text=True, creationflags=flags)
        if cfg.returncode != 0:
            raise RuntimeError_("configuring the runtime failed:\n" + (cfg.stdout + cfg.stderr)[-3000:])
    b = subprocess.run([f"{tc}/ninja/ninja.exe", "-C", bld, "CrashRecomp"], env=env, capture_output=True, text=True,
                       creationflags=flags)
    if b.returncode != 0:
        raise RuntimeError_("building the runtime failed:\n" + (b.stdout + b.stderr)[-4000:])
    with open(stamp, "w") as f:
        f.write(fp)
    log(f"built {exe}")
    return exe


def run_args(de_dir):
    """Arguments that make the built exe find the install's data and languages (and the game files)."""
    r = install_root(de_dir)
    return ["--data", os.path.join(r, "data"), "--languages", os.path.join(r, "languages")]
