// Crash of the Titans editor: the camera of custom cutscenes (cutscenes.h; tools/cotlib/cutscenes.py).
//
// A cutscene is objectives of its level (the editor writes them, tools/cotlib/cutscenes.py): the cutscene sets
// the named flag Cott_<id>_Go0 and waits for Cott_<id>_Cam and its shots' Done flags, then sets Cott_<id>_End;
// each shot with events waits for Cott_<id>_At<i> and runs them. This file reads <mod>/cott/cutscenes.txt (the
// points), and on Go0 flies the game's view camera along one smooth curve through the points (they are a guide:
// it only stops where a point has a hold time; the same flight as cutscenes.py's flight / sample), sets At<i> as
// it passes point i and Cam at the end, holds the last view until End is set and hands the camera back (a short
// blend), clearing the flags. While it plays the game's letterbox is on and the HUD hidden.
//
// Game facts used (recompiled code, docs/RESEARCH.md section 32):
//   named flags   one list at 0x824A832C {begin, end, capacity} of 8-byte entries {u32 name hash, u8 flags};
//                 flags & 0x80 = on. The hash is sub_822846C0(name, 0). sub_822166B8(ref = {hash, 0}, 0, 0)
//                 finds or adds an entry (what the objective steps do: DO_SetNamedFlag's step sub_8220F008).
//   view camera   CRenderManager (manager 12) +356: pure3d::VectorCamera; +216 position, +228 direction,
//                 +240 up, +208 "matrices valid" (0 = rebuild from the vectors) - as the runtime's free camera
//                 (camera/free_camera.cpp) writes it, after the game's camera update.

#include "cutscenes.h"
#include "species.h"
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include "../platform/platform.h"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

PPC_EXTERN_FUNC(sub_822846C0);  // name hash
PPC_EXTERN_FUNC(sub_822166B8);  // named flag: find or add
extern "C" PPC_FUNC(__imp__sub_8210C2A8);  // CSpecialAttackChargeUpBehaviour::IsChargedUp: charge (+40) >= max (+44)
PPC_EXTERN_FUNC(sub_821D7B68);  // CFrontendManager::ShowLetterBoxToggle (Lua): the in-game letterbox on <-> off
PPC_EXTERN_FUNC(sub_821D8610);  // CFrontendManager::ShowHUD(show) (Lua)
PPC_EXTERN_FUNC(sub_821DB1D8);  // CFrontendManager: play sound (group name, entry name, volume f1), as Lua's PlaySound
extern "C" PPC_FUNC(__imp__sub_82090C70);  // Lua GetTransformRow(object r4, row r5) -> vector r3
extern "C" PPC_FUNC(__imp__sub_821A96C8);  // CheckInputEvent(actor, input map type, event): the fight trees' button checks

namespace cott::cutscenes
{
    namespace
    {
        constexpr uint32_t MANAGERS = 0x824A7A24, LEVEL_INDEX = 24, LEVELS = 156, LEVEL_COUNT = 316, LEVEL_NAME = 32;
        constexpr uint32_t RENDER_MANAGER = 12;
        constexpr uint32_t FLAGS = 0x824A832C;
        constexpr uint32_t NODE_IN_GAME = 630, NODE_RUNNING = 638, NODE_RESULTS = 1175, NODE_HUB = 575, NODE_LOADING_HUB = 573, NODE_MAIN_MENU = 70;
        constexpr float BLEND_OUT = 0.6f;

        struct V3
        {
            float x = 0, y = 0, z = 0;
        };
        V3 operator+(V3 a, V3 b) { return { a.x + b.x, a.y + b.y, a.z + b.z }; }
        V3 operator-(V3 a, V3 b) { return { a.x - b.x, a.y - b.y, a.z - b.z }; }
        V3 operator*(V3 a, float s) { return { a.x * s, a.y * s, a.z * s }; }
        V3 Lerp(V3 a, V3 b, float t) { return a + (b - a) * t; }
        float Ease(float t)
        {
            t = std::clamp(t, 0.0f, 1.0f);
            return t * t * (3.0f - 2.0f * t);
        }
        V3 Norm(V3 a, V3 fallback = { 0, 0, 1 })
        {
            float n = std::sqrt(a.x * a.x + a.y * a.y + a.z * a.z);
            return n > 1e-6f ? a * (1.0f / n) : fallback;
        }

        struct Point
        {
            V3 pos, dir;
            float travel = 2.0f;
            float hold = 0.0f;
        };

        struct Cut
        {
            std::string level, id;
            std::vector<Point> points;
            std::vector<uint32_t> at, done;   // flag name hashes
            uint32_t go = 0, cam = 0, end = 0;
            float fade = 0;                   // >0: the cutscene fades to black around its start and end: the camera
                                              // starts on the first point and hands back without a blend
        };

        // The flight: runs (a curve through keys, eased in at the start and out at the end only), holds and cuts.
        struct Key
        {
            V3 pos, dir;
            int index = -1;               // the point (-1: the game's camera where the cutscene started)
        };
        struct Phase
        {
            enum Type { RUN, HOLD, CUT } type = RUN;
            std::vector<Key> keys;        // RUN: keys; CUT: the key jumped to
            std::vector<float> durs;      // RUN: seconds from each key to the next
            float hold = 0;               // HOLD
            int index = -1;               // HOLD: the point
        };

        // Steer titan attacks: while flag Cott_<id>_Atk<n> is on, the titan standing within ATTACK_RADIUS of `pos`
        // "presses" input event `event` once (the fight trees' Ground node reads attacks as input events, the AI's
        // and the player's alike: CheckInputEvent -> ExitAttackLight / Heavy / Special). The flag is cleared
        // once the titan is back in its Ground node after the attack (see Attack::left), or ATTACK_TIMEOUT seconds
        // without a press.
        struct Attack
        {
            std::string cut;
            int n = 0;
            V3 pos;
            uint32_t event = 0;
            std::string titan;    // the steered titan (its uid): bound to an actor by its first press
            uint32_t flag = 0;
            bool on = false, pressed = false;
            float t = 0;
            uint32_t missLogged = 0;
            bool hasTarget = false;   // a ranged attack's shot target (the aim helpers ask for it, see Aim)
            V3 target;
            uint32_t actor = 0;       // the actor that pressed it
            bool aimLogged = false;
            // after the press: the titan leaves its Ground node while it attacks (its fight tree stops checking
            // inputs) and comes back when the attack is over; the cutscene goes on only then (a fixed time cut long
            // attacks short: the next walk's Play was dropped mid-attack and the walk never started)
            float seen = 0;           // a.t when the titan last checked an input (stood in Ground)
            float backAt = 0;         // a.t when it came back to Ground
            bool left = false;        // it left Ground after the press (the attack played)
        };
        constexpr uint32_t SPECIAL = 9;   // EInputMapEvent_ATTACK_SPECIAL (light 8, heavy 7)
        constexpr float ATTACK_RADIUS = 3.0f, ATTACK_HOLD_AIMED = 3.5f,
                        ATTACK_TIMEOUT = 5.0f;
        // after a press (see Attack::left): Ground checks this far apart = out of Ground; back in Ground this long
        // = the attack is over; no leaving by ATTACK_IGNORED = the press did nothing; ATTACK_LONGEST = give up
        constexpr float GROUND_GAP = 0.25f, BACK_SETTLE = 0.3f, ATTACK_MIN = 0.5f, ATTACK_IGNORED = 2.0f,
                        ATTACK_LONGEST = 8.0f;
        constexpr uint32_t AIM_ROW = 77;  // GetTransformRow(77): the aim helpers' question (tools/cotlib/steer.py)

        // Play SFX events: flag Cott_<id>_Sfx<n> on -> the runtime plays sound <entry> of sound group <group> (a
        // sequence of the game's sound scripts: FE_SFX, props' "bombs", a level's, ...) and clears the flag.
        struct Sfx
        {
            std::string cut, group, entry;
            int n = 0;
            float volume = 1.0f;
            uint32_t flag = 0;
        };
        std::vector<Sfx> g_sfx;

        // Steer titan walks: flag Cott_<id>_Mv<k> is on while the titan walks to point k. The runtime clears it when a
        // titan stands within ARRIVE_RADIUS of the point (seen by the input-check hook), or when the walk takes longer
        // than its limit - then the point is out of reach: it also sets Cott_<id>_Stuck<k> (the cutscene's watchdog
        // objective stops the titan's sequencer). The game's WAIT_Sequencer_Done can't be used: nothing releases it.
        struct Walk
        {
            std::string cut;
            int k = 0;
            V3 pos;
            float limit = 30.0f, t = 0, settle = 0;
            uint32_t flag = 0, stuck = 0;
            bool on = false, arrived = false;
        };
        constexpr float ARRIVE_RADIUS = 1.2f, SETTLE = 0.4f;   // there, then a moment to finish its last step
        std::vector<Walk> g_walks;

        bool g_loaded = false, g_hashed = false;
        std::vector<Cut> g_cuts;
        std::vector<Attack> g_attacks;
        std::map<std::string, uint32_t> g_bound;
        // A pressed special: the fight tree's next check (IsChargedUp, right after the button check in the same
        // condition) finds the titan charged - AI titans usually aren't.
        bool g_chargeNext = false;   // steered titan -> its actor, from its first press
        bool g_inputProbe = false;
        bool g_playing = false;
        uint32_t g_node = 0;                // the frontend's page

        // the camera
        int g_cut = -1;               // the cutscene being played (index in g_cuts), -1 none
        std::vector<Phase> g_phases;  // the flight (built on the first camera update, from the game's camera)
        float g_time = 0;             // seconds into the flight
        int g_reached = 0, g_atSent = 0;   // points passed / their At flags set
        bool g_camDone = false, g_camSent = false;
        V3 g_pos, g_dir;              // the camera now
        bool g_blendingOut = false;
        float g_outT = 0;
        bool g_haveCamera = false;

        std::string Trim(const std::string& s)
        {
            size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
            return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
        }

        void Load()
        {
            if (g_loaded)
                return;
            g_loaded = true;
            for (const vfs::ModInfo& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "cutscenes.txt");
                for (std::string line; in && std::getline(in, line);)
                {
                    if (Trim(line).empty() || line[0] == '#')
                        continue;
                    std::vector<std::string> f;
                    std::stringstream stream(line);
                    for (std::string field; std::getline(stream, field, '\t');)
                        f.push_back(Trim(field));
                    if (f[0] == "cutscene" && f.size() >= 3)
                    {
                        Cut c;
                        c.level = f[1];
                        c.id = f[2];
                        c.fade = f.size() >= 5 ? std::max(0.0f, float(atof(f[4].c_str()))) : 0.0f;
                        g_cuts.push_back(c);
                    }
                    else if (f[0] == "point" && f.size() >= 8 && !g_cuts.empty())
                    {
                        Point p;
                        float v[7];
                        for (int i = 0; i < 7; i++)
                            v[i] = float(atof(f[i + 1].c_str()));
                        p.pos = { v[0], v[1], v[2] };
                        p.dir = Norm({ v[3], v[4], v[5] });
                        p.travel = std::max(0.0f, v[6]);
                        p.hold = f.size() >= 9 ? std::max(0.0f, float(atof(f[8].c_str()))) : 0.0f;
                        g_cuts.back().points.push_back(p);
                    }
                    else if (f[0] == "move" && f.size() >= 7)
                    {
                        Walk w;
                        w.cut = f[1];
                        w.k = atoi(f[2].c_str());
                        w.limit = std::max(1.0f, float(atof(f[3].c_str())));
                        w.pos = { float(atof(f[4].c_str())), float(atof(f[5].c_str())), float(atof(f[6].c_str())) };
                        g_walks.push_back(w);
                    }
                    else if (f[0] == "sfx" && f.size() >= 6)
                    {
                        Sfx x;
                        x.cut = f[1];
                        x.n = atoi(f[2].c_str());
                        x.group = f[3];
                        x.entry = f[4];
                        x.volume = std::clamp(float(atof(f[5].c_str())), 0.0f, 1.0f);
                        g_sfx.push_back(x);
                    }
                    else if (f[0] == "attack" && f.size() >= 7)
                    {
                        Attack a;
                        a.cut = f[1];
                        a.n = atoi(f[2].c_str());
                        a.pos = { float(atof(f[3].c_str())), float(atof(f[4].c_str())), float(atof(f[5].c_str())) };
                        a.event = uint32_t(atoi(f[6].c_str()));
                        a.titan = f.size() >= 8 ? f[7] : a.cut + "#" + f[2];
                        if (f.size() >= 11)
                        {
                            a.hasTarget = true;
                            a.target = { float(atof(f[8].c_str())), float(atof(f[9].c_str())), float(atof(f[10].c_str())) };
                        }
                        g_attacks.push_back(a);
                    }
                }
            }
            if (!g_cuts.empty())
                Log("[cott] custom cutscenes: %zu (%zu steered attacks)", g_cuts.size(), g_attacks.size());
            const char* probe = getenv("CRASH_COTT_INPUT_PROBE");
            g_inputProbe = probe && *probe && *probe != '0';
        }

        uint32_t Manager(uint32_t m) { return LoadBE32(MANAGERS + (m + 7) * 4); }

        std::string LevelName()
        {
            int32_t index = int32_t(LoadBE32(MANAGERS + LEVEL_INDEX));
            uint32_t count = LoadBE32(MANAGERS + LEVEL_COUNT);
            if (index < 0 || uint32_t(index) >= count || count > (LEVEL_COUNT - LEVELS) / 4)
                return {};
            uint32_t level = LoadBE32(MANAGERS + LEVELS + 4 * index);
            uint32_t name = level ? LoadBE32(level + LEVEL_NAME) : 0;
            return name ? std::string(reinterpret_cast<const char*>(g_memory.Translate(name))) : std::string();
        }

        float LoadF(uint32_t a)
        {
            uint32_t bits = LoadBE32(a);
            float f;
            memcpy(&f, &bits, 4);
            return f;
        }
        void StoreF(uint32_t a, float f)
        {
            uint32_t bits;
            memcpy(&bits, &f, 4);
            StoreBE32(a, bits);
        }
        V3 LoadV(uint32_t a) { return { LoadF(a), LoadF(a + 4), LoadF(a + 8) }; }
        void StoreV(uint32_t a, V3 v)
        {
            StoreF(a, v.x);
            StoreF(a + 4, v.y);
            StoreF(a + 8, v.z);
        }

        uint32_t Hash(PPCContext& ctx, uint8_t* base, const std::string& name)
        {
            static uint32_t buffer = 0;
            if (!buffer)
                buffer = GuestAlloc(128);
            std::string n = name.substr(0, 127);
            memcpy(g_memory.Translate(buffer), n.c_str(), n.size() + 1);
            PPCContext call = ctx;
            call.r3.u64 = buffer;
            call.r4.u64 = 0;
            sub_822846C0(call, base);
            return call.r3.u32;
        }

        void HashAll(PPCContext& ctx, uint8_t* base)
        {
            if (g_hashed)
                return;
            g_hashed = true;
            for (Cut& c : g_cuts)
            {
                for (size_t i = 0; i < c.points.size(); i++)
                {
                    c.at.push_back(Hash(ctx, base, "Cott_" + c.id + "_At" + std::to_string(i)));
                    c.done.push_back(Hash(ctx, base, "Cott_" + c.id + "_Done" + std::to_string(i)));
                }
                c.go = Hash(ctx, base, "Cott_" + c.id + "_Go0");
                c.cam = Hash(ctx, base, "Cott_" + c.id + "_Cam");
                c.end = Hash(ctx, base, "Cott_" + c.id + "_End");
            }
            for (Attack& a : g_attacks)
                a.flag = Hash(ctx, base, "Cott_" + a.cut + "_Atk" + std::to_string(a.n));
            for (Sfx& x : g_sfx)
                x.flag = Hash(ctx, base, "Cott_" + x.cut + "_Sfx" + std::to_string(x.n));
            for (Walk& w : g_walks)
            {
                w.flag = Hash(ctx, base, "Cott_" + w.cut + "_Mv" + std::to_string(w.k));
                w.stuck = Hash(ctx, base, "Cott_" + w.cut + "_Stuck" + std::to_string(w.k));
            }

        }

        uint32_t FindFlag(uint32_t hash)
        {
            uint32_t begin = LoadBE32(FLAGS), end = LoadBE32(FLAGS + 4);
            if (!begin || end < begin || end - begin > 8 * 100000)
                return 0;
            for (uint32_t e = begin; e < end; e += 8)
                if (LoadBE32(e) == hash)
                    return e;
            return 0;
        }

        bool GetFlag(uint32_t hash)
        {
            uint32_t e = FindFlag(hash);
            return e && (*g_memory.Translate(e + 4) & 0x80);
        }

        void SetFlag(PPCContext& ctx, uint8_t* base, uint32_t hash, bool on)
        {
            uint32_t e = FindFlag(hash);
            if (!e)
            {
                if (!on)
                    return;
                static uint32_t ref = 0;
                if (!ref)
                    ref = GuestAlloc(8);
                StoreBE32(ref, hash);
                StoreBE32(ref + 4, 0);
                PPCContext call = ctx;
                call.r3.u64 = ref;
                call.r4.u64 = 0;
                call.r5.u64 = 0;
                sub_822166B8(call, base);
                e = call.r3.u32;
                if (!e)
                    return;
            }
            uint8_t* b = g_memory.Translate(e + 4);
            *b = on ? uint8_t(*b | 0x80) : uint8_t(*b & 0x7F);
        }

        void ClearFlags(PPCContext& ctx, uint8_t* base, const Cut& c)
        {
            for (uint32_t h : c.at)
                SetFlag(ctx, base, h, false);
            for (uint32_t h : c.done)
                SetFlag(ctx, base, h, false);
            SetFlag(ctx, base, c.go, false);
            SetFlag(ctx, base, c.cam, false);
            SetFlag(ctx, base, c.end, false);
        }

        // -- the flight (as tools/cotlib/cutscenes.py: flight, sample) --------------------------------------
        std::vector<Phase> Flight(const Cut& c, V3 startPos, V3 startDir)
        {
            std::vector<Phase> phases;
            Phase run;
            run.keys.push_back({ startPos, startDir, -1 });
            size_t first = 0;
            if (c.fade > 0.0f && !c.points.empty())   // after the fade to black: start on the first point
            {
                const Point& p = c.points[0];
                Key k{ p.pos, p.dir, 0 };
                Phase cut;
                cut.type = Phase::CUT;
                cut.keys.push_back(k);
                phases.push_back(cut);
                run = Phase();
                run.keys.push_back(k);
                if (p.hold > 0.0f)
                {
                    Phase hold;
                    hold.type = Phase::HOLD;
                    hold.hold = p.hold;
                    hold.index = 0;
                    phases.push_back(hold);
                }
                first = 1;
            }
            auto flush = [&](const Key& k) {
                if (!run.durs.empty())
                    phases.push_back(run);
                run = Phase();
                run.keys.push_back(k);
            };
            for (size_t i = first; i < c.points.size(); i++)
            {
                const Point& p = c.points[i];
                Key k{ p.pos, p.dir, int(i) };
                if (p.travel <= 0.0f)
                {
                    flush(k);
                    Phase cut;
                    cut.type = Phase::CUT;
                    cut.keys.push_back(k);
                    phases.push_back(cut);
                }
                else
                {
                    run.keys.push_back(k);
                    run.durs.push_back(p.travel);
                }
                if (p.hold > 0.0f)
                {
                    flush(k);
                    Phase hold;
                    hold.type = Phase::HOLD;
                    hold.hold = p.hold;
                    hold.index = int(i);
                    phases.push_back(hold);
                }
            }
            if (!run.durs.empty())
                phases.push_back(run);
            return phases;
        }

        V3 Catmull(V3 a, V3 b, V3 c, V3 d, float u)
        {
            float u2 = u * u, u3 = u2 * u;
            auto f = [&](float p0, float p1, float p2, float p3) {
                return 0.5f * (2 * p1 + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2 + (-p0 + 3 * p1 - 3 * p2 + p3) * u3);
            };
            return { f(a.x, b.x, c.x, d.x), f(a.y, b.y, c.y, d.y), f(a.z, b.z, c.z, d.z) };
        }

        // The camera t seconds into the flight; returns whether the flight is over. reached = points passed.
        bool Sample(const std::vector<Phase>& phases, float t, V3& pos, V3& dir, int& reached)
        {
            for (const Phase& ph : phases)
            {
                if (ph.type == Phase::CUT)
                {
                    pos = ph.keys[0].pos;
                    dir = ph.keys[0].dir;
                    reached = std::max(reached, ph.keys[0].index + 1);
                    continue;
                }
                if (ph.type == Phase::HOLD)
                {
                    reached = std::max(reached, ph.index + 1);
                    if (t < ph.hold)
                        return false;
                    t -= ph.hold;
                    continue;
                }
                float total = 0;
                for (float d : ph.durs)
                    total += d;
                if (t >= total)
                {
                    pos = ph.keys.back().pos;
                    dir = ph.keys.back().dir;
                    reached = std::max(reached, ph.keys.back().index + 1);
                    t -= total;
                    continue;
                }
                float s = Ease(t / total) * total;
                size_t j = 0;
                while (j + 1 < ph.durs.size() && s >= ph.durs[j])
                {
                    s -= ph.durs[j];
                    j++;
                }
                float u = std::min(1.0f, s / ph.durs[j]);
                reached = std::max(reached, ph.keys[j].index + 1);
                const Key& k0 = ph.keys[j > 0 ? j - 1 : 0];
                const Key& k1 = ph.keys[j];
                const Key& k2 = ph.keys[j + 1];
                const Key& k3 = ph.keys[std::min(ph.keys.size() - 1, j + 2)];
                pos = Catmull(k0.pos, k1.pos, k2.pos, k3.pos, u);
                dir = Norm(Catmull(k0.dir, k1.dir, k2.dir, k3.dir, u), k2.dir);
                return false;
            }
            return true;
        }

        uint32_t ViewCamera()
        {
            uint32_t rm = Manager(RENDER_MANAGER);
            return rm ? LoadBE32(rm + 356) : 0;
        }
    }

    namespace
    {
        std::chrono::steady_clock::time_point g_lastAttackTick;

        void RunAttacks(PPCContext& ctx, uint8_t* base)
        {
            auto now = std::chrono::steady_clock::now();
            float dt = std::clamp(std::chrono::duration<float>(now - g_lastAttackTick).count(), 0.0f, 0.1f);
            g_lastAttackTick = now;
            g_chargeNext = false;
            for (Walk& w : g_walks)
            {
                bool on = g_playing && GetFlag(w.flag);
                if (on && !w.on)
                {
                    w.t = 0;
                    w.settle = 0;
                    w.arrived = false;
                }
                w.on = on;
                if (!on)
                    continue;
                w.t += dt;
                if (w.arrived && (w.settle += dt) >= SETTLE)
                {
                    SetFlag(ctx, base, w.flag, false);
                    w.on = false;
                }
                else if (w.t > w.limit)
                {
                    SetFlag(ctx, base, w.stuck, true);
                    SetFlag(ctx, base, w.flag, false);
                    w.on = false;
                    Log("[cott] cutscene %s: walk %d took over %.0f s (the titan can't get there): stopped, going on",
                        w.cut.c_str(), w.k, w.limit);
                }
            }
            // an attack: flag Atk<n> on -> the steered titan's next input check gets the press (ForceInput); the
            // flag goes off once the attack had time to play, or when no titan pressed it in time
            for (Attack& a : g_attacks)
            {
                if (!g_playing)
                {
                    a.on = false;
                    continue;
                }
                bool flag = GetFlag(a.flag);
                if (flag && !a.on)
                {
                    a.on = true;
                    a.pressed = false;
                    a.aimLogged = false;
                    a.left = false;
                    a.seen = a.backAt = 0;
                    a.t = 0;
                    Log("[cott] steer attack %s #%d: event %u at (%.1f %.1f %.1f)", a.cut.c_str(), a.n, a.event,
                        a.pos.x, a.pos.y, a.pos.z);
                }
                else if (!flag && a.on)
                    a.on = false;
                if (!a.on)
                    continue;
                a.t += dt;
                bool over = false;
                const char* why = "";
                if (a.pressed)
                {
                    if (!a.left && a.t - a.seen > GROUND_GAP)
                        a.left = true;                          // out of Ground now: attacking
                    bool inGround = a.t - a.seen <= GROUND_GAP;
                    if (a.left && inGround && a.t - a.backAt >= BACK_SETTLE &&
                        a.t >= (a.hasTarget ? ATTACK_HOLD_AIMED : ATTACK_MIN))
                        over = true, why = "done, the cutscene goes on";
                    else if (!a.left && a.t >= ATTACK_IGNORED)
                        over = true, why = "the titan didn't attack (it stayed in Ground): the cutscene goes on";
                    else if (a.t >= ATTACK_LONGEST)
                        over = true, why = "the attack runs long: the cutscene goes on";
                }
                else if (a.t >= ATTACK_TIMEOUT)
                    over = true, why = "no titan pressed it (timeout)";
                if (over)
                {
                    Log("[cott] steer attack %s #%d: %s (%.2f s)", a.cut.c_str(), a.n, why, a.t);
                    SetFlag(ctx, base, a.flag, false);
                    a.on = false;
                }
            }
        }

        bool Guest(uint32_t a) { return a >= 0x80000000u && a < 0xC0000000u && !(a & 3); }

        // A cutscene looks like the game's own: its letterbox (the black bars) on and the HUD off while it plays.
        // The frontend manager (manager 6) holds the letterbox widget at +12532 (byte +12536 & 0x40: showing);
        // ShowLetterBoxToggle flips it (and the HUD the other way), ShowHUD(show) sets the HUD.
        constexpr uint32_t FRONTEND_MANAGER = 6, LETTERBOX_FLAGS = 12536;
        bool g_cinematic = false;

        void PlaySfx(PPCContext& ctx, uint8_t* base, const Sfx& x)
        {
            uint32_t fm = LoadBE32(0x824A7A24 + (FRONTEND_MANAGER + 7) * 4);
            if (!Guest(fm))
                return;
            static uint32_t names = 0;
            if (!names)
                names = GuestAlloc(256);
            std::string g = x.group.substr(0, 127), e = x.entry.substr(0, 127);
            memcpy(g_memory.Translate(names), g.c_str(), g.size() + 1);
            memcpy(g_memory.Translate(names + 128), e.c_str(), e.size() + 1);
            PPCContext call = ctx;
            call.r3.u64 = fm;
            call.r4.u64 = names;
            call.r5.u64 = names + 128;
            call.f1.f64 = x.volume;
            sub_821DB1D8(call, base);
            long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                               std::chrono::system_clock::now().time_since_epoch()).count();
            Log("[cott] cutscene %s: sound %s / %s (volume %.2f) at %lld", x.cut.c_str(), g.c_str(), e.c_str(), x.volume, ms);
        }

        void HideHUD(PPCContext& ctx, uint8_t* base)
        {
            uint32_t fm = LoadBE32(0x824A7A24 + (FRONTEND_MANAGER + 7) * 4);
            if (!Guest(fm))
                return;
            PPCContext call = ctx;
            call.r3.u64 = fm;
            call.r4.u64 = 0;
            sub_821D8610(call, base);
        }

        void SetCinematic(PPCContext& ctx, uint8_t* base, bool on)
        {
            uint32_t fm = LoadBE32(0x824A7A24 + (FRONTEND_MANAGER + 7) * 4);
            if (!Guest(fm))
                return;
            bool shown = (*g_memory.Translate(fm + LETTERBOX_FLAGS) & 0x40) != 0;
            if (shown != on)
            {
                PPCContext call = ctx;
                call.r3.u64 = fm;
                sub_821D7B68(call, base);
            }
            PPCContext call = ctx;
            call.r3.u64 = fm;
            call.r4.u64 = on ? 0 : 1;
            sub_821D8610(call, base);
            g_cinematic = on;
            Log("[cott] cutscene look %s (letterbox %s, HUD %s)", on ? "on" : "off", on ? "shown" : "hidden",
                on ? "hidden" : "shown");
        }

        // The position of the actor that a fight-tree condition checks: CheckInputEvent's object is a part of the
        // actor whose +148 points back at the actor (seen: A2057EF0 -> A2057EB0, the player); the actor's
        // transform is at +44 (a 4x4 row-major matrix), row 3 the position (as Lua's GetTransformRow,
        // sub_82090C70, and the runtime's free camera read it).
        uint32_t ActorOf(uint32_t part) { return Guest(part) ? LoadBE32(part + 148) : 0; }

        bool ActorPos(uint32_t part, V3& out)
        {
            uint32_t actor = ActorOf(part);
            if (!Guest(actor))
                return false;
            uint32_t m = LoadBE32(actor + 44);
            if (!Guest(m))
                return false;
            out = LoadV(m + 48);
            return std::isfinite(out.x) && std::isfinite(out.y) && std::isfinite(out.z);
        }
    }

    // After a press: how long the titan stays out of its Ground node (it stops checking inputs while it attacks or
    // turns); logged when it is back, to tell an attack (a second or more) from a turn or an ignored press.
    struct PressWatch
    {
        std::chrono::steady_clock::time_point at, last;
        std::string what;
    };
    static std::map<uint32_t, PressWatch> g_pressWatch;

    // Test only (COTT_INPUT_HITS): an input check that passed, with the actor's position.
    void ProbeHit(uint32_t actor, uint32_t type, uint32_t event)
    {
        V3 p{};
        ActorPos(actor, p);
        Log("[cott] input hit: actor %08X type %u event %u t %lld pos %.2f %.2f", actor, type, event,
            (long long)std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count(), p.x, p.z);
    }

    bool ForceInput(PPCContext& ctx, uint8_t* base, uint32_t actor, uint32_t type, uint32_t event)
    {
        {
            auto pw = g_pressWatch.find(actor);
            if (pw != g_pressWatch.end())
            {
                auto now = std::chrono::steady_clock::now();
                float gap = std::chrono::duration<float>(now - pw->second.last).count();
                float since = std::chrono::duration<float>(now - pw->second.at).count();
                if (gap > 0.25f)
                {
                    Log("[cott] steer attack %s: out of Ground for %.2f s (back %.2f s after the press)",
                        pw->second.what.c_str(), gap, since);
                    g_pressWatch.erase(pw);
                }
                else if (since > 4.0f)
                {
                    Log("[cott] steer attack %s: never left Ground (the press did nothing)", pw->second.what.c_str());
                    g_pressWatch.erase(pw);
                }
                else
                    pw->second.last = now;
            }
        }
        // a pressed attack's titan checking an input: it stands in its Ground node
        {
            uint32_t who = ActorOf(actor);
            for (Attack& a : g_attacks)
                if (a.on && a.pressed && a.actor == who && who)
                {
                    if (a.left && a.t - a.seen > GROUND_GAP)
                        a.backAt = a.t;                         // back from the attack
                    else if (!a.left && a.t - a.seen > GROUND_GAP && a.seen > 0)
                    {
                        a.left = true;
                        a.backAt = a.t;
                    }
                    a.seen = a.t;
                }
        }
        // a steered titan's walk: arrived when a titan stands at the point
        for (Walk& w : g_walks)
        {
            if (!w.on || w.arrived)
                continue;
            V3 p;
            if (!ActorPos(actor, p))
                continue;
            float dx = p.x - w.pos.x, dz = p.z - w.pos.z;
            if (dx * dx + dz * dz <= ARRIVE_RADIUS * ARRIVE_RADIUS)
                w.arrived = true;
        }
        if (g_inputProbe)
        {
            static std::map<uint64_t, int> seen;
            uint64_t key = (uint64_t(actor) << 32) | (type << 16) | event;
            if (seen.size() < 400 && !seen.count(key))
            {
                seen[key] = 1;
                V3 p;
                bool ok = ActorPos(actor, p);
                Log("[cott] input check: actor %08X type %u event %u pos %s (%.1f %.1f %.1f)", actor, type, event,
                    ok ? "ok" : "?", p.x, p.y, p.z);
            }
        }
        for (Attack& a : g_attacks)
        {
            if (!a.on || a.pressed || a.event != event)
                continue;
            uint32_t who = ActorOf(actor);
            auto bound = g_bound.find(a.titan);
            if (bound != g_bound.end())
            {
                // this titan pressed before: only it (wherever an earlier attack took it)
                if (bound->second != who)
                    continue;
                a.pressed = true;
                a.t = 0;
                a.actor = who;
                g_chargeNext = event == SPECIAL;
                Log("[cott] steer attack %s #%d: pressed by %s (actor %08X)", a.cut.c_str(), a.n, a.titan.c_str(), who);
                {
                    auto now = std::chrono::steady_clock::now();
                    g_pressWatch[actor] = { now, now, a.cut + " #" + std::to_string(a.n) + " event " + std::to_string(event) };
                }
                return true;
            }
            V3 p;
            if (!ActorPos(actor, p))
                continue;
            float dx = p.x - a.pos.x, dz = p.z - a.pos.z;  // ground distance: a point may sit above the floor
            if (dx * dx + dz * dz > ATTACK_RADIUS * ATTACK_RADIUS)
            {
                if (a.missLogged++ % 120 == 0)
                    Log("[cott] steer attack %s #%d: actor %08X checks it at (%.1f %.1f %.1f), too far", a.cut.c_str(),
                        a.n, actor, p.x, p.y, p.z);
                continue;
            }
            a.pressed = true;
            a.t = 0;
            g_chargeNext = event == SPECIAL;
            g_bound[a.titan] = who;
            a.actor = who;
            {
                auto now = std::chrono::steady_clock::now();
                g_pressWatch[actor] = { now, now, a.cut + " #" + std::to_string(a.n) + " event " + std::to_string(event) };
            }
            Log("[cott] steer attack %s #%d: pressed by %s, now actor %08X (type %u)", a.cut.c_str(), a.n, a.titan.c_str(),
                who, type);
            return true;
        }
        return false;
    }

    bool ChargeNext()
    {
        bool c = g_chargeNext;
        g_chargeNext = false;
        return c;
    }

    bool Aim(uint32_t actor, float out[3])
    {
        for (Attack& a : g_attacks)
        {
            if (!a.on || !a.pressed || !a.hasTarget || a.actor != actor)
                continue;
            out[0] = a.target.x;
            out[1] = a.target.y;
            out[2] = a.target.z;
            if (!a.aimLogged)
            {
                a.aimLogged = true;
                Log("[cott] steer attack %s #%d: %s shoots at (%.1f %.1f %.1f)", a.cut.c_str(), a.n, a.titan.c_str(),
                    a.target.x, a.target.y, a.target.z);
            }
            return true;
        }
        return false;
    }

    bool Active() { return g_cut >= 0; }

    void RunPending(PPCContext& ctx, uint8_t* base)
    {
        Load();
        if (g_cuts.empty())
            return;
        HashAll(ctx, base);
        RunAttacks(ctx, base);
        if (g_playing)
            for (Sfx& x : g_sfx)
                if (GetFlag(x.flag))
                {
                    SetFlag(ctx, base, x.flag, false);
                    PlaySfx(ctx, base, x);
                }
        // The pause menu (and what comes after it: options, leaving the level) is drawn by the HUD too.
        const bool page = g_node != NODE_IN_GAME && g_node != NODE_RUNNING;
        if (g_playing && g_cut >= 0 && !g_blendingOut && g_cinematic == page)
            SetCinematic(ctx, base, !page);
        if (g_cinematic && g_playing)
            HideHUD(ctx, base);         // the game's HUD update shows it again: keep it hidden
        if (!g_playing)
        {
            if (g_cut >= 0)
                Log("[cott] cutscene stopped: left the level");
            // At the results screen already: its texts and the episode screen's are drawn by the HUD, and once the level
            // is gone neither the HUD nor the letterbox can be switched any more.
            if (g_cinematic)
                SetCinematic(ctx, base, false);
            g_cinematic = false;
            g_cut = -1;
            return;
        }
        std::string level = LevelName();
        // a cutscene starting: its first Go flag
        if (g_cut < 0)
        {
            for (size_t k = 0; k < g_cuts.size(); k++)
            {
                Cut& c = g_cuts[k];
                if (c.points.empty() || plat::CompareNoCase(c.level.c_str(), level.c_str()) != 0 || !GetFlag(c.go))
                    continue;
                for (uint32_t h : c.at)           // a replay (or a respawn): start clean
                    SetFlag(ctx, base, h, false);
                for (uint32_t h : c.done)
                    SetFlag(ctx, base, h, false);
                SetFlag(ctx, base, c.cam, false);
                SetFlag(ctx, base, c.end, false);
                SetFlag(ctx, base, c.go, false);
                g_cut = int(k);
                SetCinematic(ctx, base, true);
                g_blendingOut = false;
                g_haveCamera = false;
                g_phases.clear();
                g_time = 0;
                g_reached = g_atSent = 0;
                g_camDone = g_camSent = false;
                Log("[cott] cutscene %s started (%zu points)", c.id.c_str(), c.points.size());
                break;
            }
            if (g_cut < 0)
                return;
        }
        Cut& c = g_cuts[g_cut];
        if (g_blendingOut)
            return;
        // the camera passed points: their shots' events start; the flight is over: the cutscene may end
        while (g_atSent < g_reached && g_atSent < int(c.at.size()))
            SetFlag(ctx, base, c.at[g_atSent++], true);
        if (g_camDone && !g_camSent)
        {
            SetFlag(ctx, base, c.cam, true);
            g_camSent = true;
        }
        if (GetFlag(c.end))
        {
            g_blendingOut = true;
            SetCinematic(ctx, base, false);
            g_outT = 0;
            ClearFlags(ctx, base, c);
            Log("[cott] cutscene %s ended", c.id.c_str());
        }
    }

    void Camera(PPCContext& ctx, uint8_t* base, float dt)
    {
        (void)ctx;
        (void)base;
        if (g_cut < 0)
            return;
        uint32_t view = ViewCamera();
        if (!view)
            return;
        Cut& c = g_cuts[g_cut];
        V3 gamePos = LoadV(view + 216), gameDir = Norm(LoadV(view + 228));
        if (!g_haveCamera)
        {
            g_pos = gamePos;
            g_dir = gameDir;
            g_phases = Flight(c, gamePos, gameDir);
            g_haveCamera = true;
        }
        // the camera update runs more than once a frame (dt each time): time the flight with the real clock
        {
            static std::chrono::steady_clock::time_point last;
            auto now = std::chrono::steady_clock::now();
            dt = std::clamp(std::chrono::duration<float>(now - last).count(), 0.0f, 0.1f);
            last = now;
        }
        if (g_blendingOut)
        {
            g_outT += dt;
            float w = c.fade > 0.0f ? 0.0f : 1.0f - Ease(g_outT / BLEND_OUT);   // faded to black: hand back at once
            if (w <= 0.0f)
            {
                g_cut = -1;
                return;
            }
            StoreV(view + 216, Lerp(gamePos, g_pos, w));
            StoreV(view + 228, Norm(Lerp(gameDir, g_dir, w), gameDir));
            StoreV(view + 240, { 0, 1, 0 });
            *g_memory.Translate(view + 208) = 0;
            return;
        }
        if (!g_camDone)
        {
            g_time += dt;
            int reached = 0;
            g_camDone = Sample(g_phases, g_time, g_pos, g_dir, reached);
            if (g_camDone)
                reached = int(c.points.size());
            if (reached > g_reached || g_camDone)
                Log("[cott] cutscene camera: %.2f s, passed %d point(s)%s (%.1f %.1f %.1f)", g_time, reached,
                    g_camDone ? ", flight over" : "", g_pos.x, g_pos.y, g_pos.z);
            g_reached = std::max(g_reached, reached);
        }
        StoreV(view + 216, g_pos);
        StoreV(view + 228, g_dir);
        StoreV(view + 240, { 0, 1, 0 });
        *g_memory.Translate(view + 208) = 0;
    }

    void NoteFrontendNode(uint32_t node)
    {
        g_node = node;
        if (node == NODE_IN_GAME)
            g_playing = true;
        else if (node == NODE_RESULTS || node == NODE_HUB || node == NODE_LOADING_HUB || node == NODE_MAIN_MENU)
            g_playing = false;
    }
}

#include "species.h"
// CheckInputEvent (the native behind the fight trees' input exits): a steered titan's attack press.
PPC_FUNC(sub_821A96C8)
{
    uint32_t actor = ctx.r3.u32, type = ctx.r4.u32, event = ctx.r5.u32;
    ctx.r5.u64 = cott::species::Input(actor, event);
    if (event && !ctx.r5.u32)
    {
        ctx.r3.u64 = 0;
        return;
    }
    __imp__sub_821A96C8(ctx, base);
    static const bool probeHits = std::getenv("COTT_INPUT_HITS") != nullptr;
    if (probeHits && (ctx.r3.u32 & 0xFF))
        cott::cutscenes::ProbeHit(actor, type, event);
    if (!(ctx.r3.u32 & 0xFF) && cott::cutscenes::ForceInput(ctx, base, actor, type, event))
        ctx.r3.u64 = 1;
}

// IsChargedUp: a steered titan's special press finds it charged (fills its charge, the special then uses it up).
PPC_FUNC(sub_8210C2A8)
{
    if (cott::cutscenes::ChargeNext() && ctx.r3.u32)
    {
        StoreBE32(ctx.r3.u32 + 40, LoadBE32(ctx.r3.u32 + 44));
        Log("[cott] steer attack: special charged");
    }
    __imp__sub_8210C2A8(ctx, base);
}

// GetTransformRow: row 77 doesn't exist; the aim helpers of the patched fight trees ask it for the titan's shot target
// (x > 1e29: none, they fire as the game does).
PPC_FUNC(sub_82090C70)
{
    if (ctx.r5.u32 != 77 && ctx.r5.u32 != 79)
    {
        __imp__sub_82090C70(ctx, base);
        return;
    }
    float t[3] = { 1e30f, 0.0f, 0.0f };
    if (ctx.r5.u32 == 79)
    {
        // row 79: the lock-on special's state (species.cpp), for the custom titans' lock helpers
        t[0] = float(cott::species::LockState());
        t[1] = cott::species::RollGoesOn() ? 1.0f : 0.0f;
        for (int i = 0; i < 3; i++)
        {
            uint32_t bits;
            memcpy(&bits, &t[i], 4);
            StoreBE32(ctx.r3.u32 + 4 * i, bits);
        }
        return;
    }
    cott::cutscenes::Aim(ctx.r4.u32, t);
    for (int i = 0; i < 3; i++)
    {
        uint32_t bits;
        memcpy(&bits, &t[i], 4);
        StoreBE32(ctx.r3.u32 + 4 * i, bits);
    }
}

// Gameplay zones share the level and view helpers above, but never start a cutscene or lock controls.
namespace cott::gameplay
{
    using namespace cott::cutscenes;
    struct Zone
    {
        std::string level;
        std::string mode;
        V3 center, half, axes[3], position, direction, up;

        bool Contains(V3 delta) const
        {
            auto along = [delta](V3 a) {
                return std::abs(delta.x * a.x + delta.y * a.y + delta.z * a.z);
            };
            return along(axes[0]) <= half.x && along(axes[1]) <= half.y && along(axes[2]) <= half.z;
        }
    };

    static std::vector<Zone> ReadZones()
    {
        std::vector<Zone> zones;
        for (const vfs::ModInfo& mod : vfs::Mods())
        {
            std::ifstream in(mod.root / "cott" / "cameras.txt");
            for (std::string line; std::getline(in, line);)
            {
                std::istringstream row(line);
                Zone z;
                row >> z.level >> z.mode;
                if (z.mode != "follow" && z.mode != "stick")
                    continue;
                auto read = [&](V3& v) {
                    return (row >> v.x >> v.y >> v.z) && std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
                };
                if (read(z.center) && read(z.half) && read(z.axes[0]) && read(z.axes[1]) && read(z.axes[2])
                    && read(z.position) && read(z.direction) && read(z.up))
                    zones.push_back(z);
            }
        }
        return zones;
    }

    bool Camera(uint32_t view, float x, float y, float playerZ)
    {
        static const bool probe = std::getenv("COTT_CAMERA_PROBE") != nullptr;
        static unsigned samples = 0;
        if (probe && samples++ % 120 == 0)
            Log("[cott] player %.2f %.2f %.2f playing %d cut %d", x, y, playerZ, g_playing, Active());
        if (!g_playing || Active())
            return false;
        static const auto zones = ReadZones();
        if (probe && samples % 120 == 1)
            Log("[cott] zones %zu in %s", zones.size(), LevelName().c_str());
        if (zones.empty())
            return false;
        const auto level = LevelName();
        const V3 player{x, y, playerZ};
        static const Zone* last = nullptr;
        static V3 previous;
        for (const Zone& z : zones)
        {
            V3 delta = player - z.center;
            if (!z.Contains(delta) || plat::CompareNoCase(level.c_str(), z.level.c_str()) != 0)
                continue;
            V3 pos = z.mode == "follow" ? z.position + delta : z.position;
            if (probe && (last != &z || std::abs(previous.x - x) + std::abs(previous.y - y)
                          + std::abs(previous.z - playerZ) > 0.5f))
            {
                Log("[cott] camera %s %s player %.2f %.2f %.2f view %.2f %.2f %.2f",
                    level.c_str(), z.mode.c_str(), x, y, playerZ, pos.x, pos.y, pos.z);
                previous = player;
                last = &z;
            }
            StoreV(view + 216, pos);
            StoreV(view + 228, z.direction);
            StoreV(view + 240, z.up);
            *g_memory.Translate(view + 208) = 0;
            return true;
        }
        if (last)
        {
            Log("[cott] camera returned to game");
            last = nullptr;
        }
        return false;
    }
}

void cott::cutscenes::PlayGameSound(PPCContext& ctx, uint8_t* base, const char* group, const char* entry, float volume)
{
    Sfx x;
    x.cut = "lock-on";
    x.group = group;
    x.entry = entry;
    x.volume = volume;
    PlaySfx(ctx, base, x);
}
