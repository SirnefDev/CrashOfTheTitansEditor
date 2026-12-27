// Crash of the Titans editor: behavior graphs of fully custom titans (docs/RESEARCH.md §57).
//
// A titan listed in <mod>/cott/behavior.txt (tools/cotlib/behavior.py) doesn't run the game's decision tree. Its graph
// (behavior_graph.h) is stepped once a frame instead and drives it with what the game's own AI tasks use:
//   walking     the NPC's approach behaviour (CAITaskApproachTargetActor, CAITaskGuard): the game's pathfinding
//   returning   the same, to the point where it was when it first showed up after its fight tree got its name (sub_82119D28:
//               once for every titan that spawns; the game uses the memory of dead ones again)
//   facing      message 39 / 2, "face the target" on or off
//   attacks     the fight tree's own exits out of Ground (species.cpp asks Exit), so an attack plays as always; combo steps
//               after the first through private copies of the light attack (species.py STEP)
//   guard       the fight tree's Block (118..149); its own way out is the shove, so species.py adds one to Ground
// and it knows about Crash from
//   hits        his damage message (sub_82113470): hit or blocked, and by whom
//   his moves   the record his fight tree, or that of the titan he rides, is in; <mod>/cott/moves.txt names them
//
// Game facts (recompiled code). NPC = the object the AI manager lists, also the fight tree's "actor" (species.cpp):
//   CAIManager      +4 + 36*i the AI's targets (Crash), +148 their count; +200 the NPCs, +280 their count
//   NPC             +24 & 0x40 active, +156 its actor (+52 & 0x40 gone, +44 its matrix, position at +48),
//                   +208 approach behaviour, +224 combat behaviour, +232 fight tree, vtable +108 its input map
//   input map       +36 driven by a controller (jacked)
//   approach        +40 -> the target actor's aim point (null for some frames while Crash is set up at a level's start),
//                   +44 point, +56 mode (1 actor, 2 point), +60 range, +64 speed, +68 2 = stop in range,
//                   +72 1 = pathfinding, vtable +44 SetActive; sub_8213D590 sets the target actor
//   decision tree   sub_8209AE30 / sub_8209BC08 / sub_8209AE10(manager, tree, behaviour) start / step / stop;
//                   behaviour +36 the NPC. The start also makes what other AI code reads: only the step can be left out
//   damageable      +24 & 0x40 active, +244 the hit being handled: +20 result (0 hit, 1 blocked, 2 deflected, 4 evaded),
//                   +36 damage, +64 the attacking actor
//   message         +4 kind (12 = damage), +16 its sub kind (0 = a hit)
//   tree player     fight tree +28: +16 its actor, +40 the exit selector, +48 the NPC, +72 the record it is in (+32 its index)
//   DO_SpawnEnemy   an objective's step, run = sub_82210F80: +60 its locator's name id, +12 the actor once it has spawned
//   players         0x824A76A4 +16 / +20 the Crashes, +24 / +28 the titans they ride
#include "behavior.h"
#include "behavior_graph.h"
#include "cutscenes.h"
#include "species.h"
#include "projectiles.h"
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"

#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <mutex>
#include <random>
#include <set>

extern "C" PPC_FUNC(__imp__sub_8209BC08);   // decision tree step
extern "C" PPC_FUNC(__imp__sub_8209AE10);   // decision tree stop
extern "C" PPC_FUNC(__imp__sub_82113470);   // damageable behaviour: message (this, actor, message)
extern "C" PPC_FUNC(__imp__sub_820A0160);   // tree player: look for a way out of the current record
extern "C" PPC_FUNC(__imp__sub_82210F80);   // DO_SpawnEnemy: run (this, ...)
extern "C" PPC_FUNC(__imp__sub_82119D28);   // fight tree: set its subtype name (this, text)
extern "C" PPC_FUNC(__imp__sub_8213D3C0);   // approach behaviour: update (this, f1 = step)
PPC_EXTERN_FUNC(sub_8210FC38);              // damageable behaviour: how hard a hit of a strength is (this, f1)
PPC_EXTERN_FUNC(sub_8213D590);              // approach behaviour: target actor
PPC_EXTERN_FUNC(sub_82115B58);              // combat behaviour: target actor (0 = none)
PPC_EXTERN_FUNC(sub_82097180);              // message 39 (facing): constructor
PPC_EXTERN_FUNC(sub_82097260);              // its destructor
PPC_EXTERN_FUNC(sub_820936E8);              // guard message: constructor
PPC_EXTERN_FUNC(sub_82093760);              // its destructor
PPC_EXTERN_FUNC(sub_82090268);              // send a message to an actor
PPC_EXTERN_FUNC(sub_820902E0);              // ask an actor (the message carries the answer)

namespace cott::behavior
{
namespace
{
    constexpr uint32_t GROUND = 12, GROUND_LAST = 17;
    constexpr uint32_t EXIT_LIGHT = 29, EXIT_HEAVY = 84, EXIT_SPECIAL = 116, EXIT_GUARD = 132;
    constexpr uint32_t LIGHT = 75, SINGLE = 76, COMBO = 78;     // the game picks one by the AI's LIGHT / COMBO1 event
    constexpr uint32_t LIGHT_NODE = 30, LIGHT_DONE = 77, LIGHT_LAST = 83;
    constexpr uint32_t BLOCK = 118, BLOCK_LAST = 149, EXIT_BLOCK = 117, SHOVE_IDLE = 132, SHOVE_BLOCKED = 148, DODGE = 150;
    constexpr uint32_t SHOVE = 133, SHOVE_LAST = 139;           // the guard attack: among Block's records, but no guard
    constexpr uint32_t GUARD_LEAVE = 29990;     // species.py
    constexpr uint32_t HIT = 190, HIT_LAST = 0x10000;           // hit, stunned, thrown: Strong's own moves all come before
    constexpr uint32_t PLAYERS = 0x824A76A4;
    constexpr uint32_t CRASH_EXITS = 0x821645E0;                // the exit selector of Crash's own fight tree
    constexpr float HELD_RADIUS = 3.0f;         // guarding a smaller circle than this = the editor's "AI off"
    constexpr float FACING = 0.77f;             // an attack starts facing Crash within about 40 degrees...
    constexpr float FACING_WAIT = 0.7f;         // ... or after turning for this long
    constexpr float AWAY_STEP = 6.0f;
    constexpr double STUCK = 3.0, STUCK_REST = 5.0;     // no nearer to home for this long: gives up, tries again later

    struct V3 { float x = 0, y = 0, z = 0; };

    struct Brain
    {
        const Graph* graph = nullptr;
        std::string titan;
        State state;
        bool tree = false;                      // the game steps its decision tree (the titan may think)
        bool native = false;                    // ... and it really ran: the titan wasn't known yet
        uint32_t behaviour = 0;
        uint32_t node = 0;                      // where its fight tree is
        double groundAt = -1, now = 0, turning = 0;
        int request = -1, attacking = -1, done = -1;
        uint32_t step = 0;                      // the combo step it is in, 0..
        bool entered = false;                   // ... and its light attack has begun
        int guarding = -1;
        bool raised = false, lower = false;     // the guard: is up / may come down
        bool left = false, broken = false;      // the attack: left Ground / something else interrupted it
        double pressed = 0;
        std::chrono::steady_clock::time_point asked;    // when `request` was made: a jacked titan isn't stepped
        Move move = Move::None;
        bool facing = false, faced = false;
        float nearest = 1e9f;                   // on the way home: how near it has come, and when
        double nearer = 0, gaveUp = -1e9;
        V3 last;
    };

    std::mutex lock;
    std::map<uint32_t, Brain> brains;           // by NPC
    std::map<uint32_t, V3> homes;               // by NPC: where it spawned
    std::set<uint32_t> spawned;                 // fight trees of titans that just spawned
    std::map<uint32_t, const Graph*> spawning;  // by actor: a spawned enemy's own graph (its own radiuses), until it's seen
    std::map<uint32_t, const Graph*> own;       // by NPC: the same, from then on
    struct Hits { bool hurt = false, blocked = false; };
    std::map<uint32_t, Hits> hits;              // by actor: what Crash did to it since its last step
    uint32_t moves[2][2]{};                     // [player][on foot, on a titan]: what he is doing

    struct Entry { std::string titan; Graph graph; };
    const std::map<uint64_t, Entry>& Graphs()   // by the fight tree's subtype id
    {
        static const auto graphs = [] {
            std::map<uint64_t, Entry> all;
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "behavior.txt");
                if (in)
                    for (auto& [name, graph] : Read(in))
                    {
                        uint64_t id = 0;        // sub_822845A0, as species.cpp's NameId
                        for (unsigned char c : name)
                            id = (id * 65599) ^ c;
                        all.emplace(id, Entry{ name, std::move(graph) });
                    }
            }
            if (!all.empty())
                Log("[cott] behavior graphs: %zu", all.size());
            return all;
        }();
        return graphs;
    }

    const std::map<uint64_t, Graph>& Spawns()   // the graphs of enemies with their own radiuses, by their locator's id
    {
        static const auto graphs = [] {
            std::map<uint64_t, Graph> all;
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "behavior.txt");
                if (!in)
                    continue;
                const auto titans = Read(in);
                in.clear();
                in.seekg(0);
                for (const auto& [locator, s] : ReadSpawned(in))
                    if (auto it = titans.find(s.titan); it != titans.end())
                        all.emplace(locator, Adjusted(it->second, s));
            }
            if (!all.empty())
                Log("[cott] enemies with their own radiuses: %zu", all.size());
            return all;
        }();
        return graphs;
    }

    // "tree index bits": what Crash does in a fight tree's records (cotlib/behavior.py moves_text).
    const std::map<std::string, std::map<uint32_t, uint32_t>>& Moves()
    {
        static const auto table = [] {
            std::map<std::string, std::map<uint32_t, uint32_t>> all;
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "moves.txt");
                std::string tree;
                uint32_t index, bits;
                while (in >> tree >> index >> bits) all[tree].emplace(index, bits);
            }
            return all;
        }();
        return table;
    }

    const char* TreeName(uint32_t selector)     // the exit selectors the game's tree classes install
    {
        switch (selector)
        {
        case 0x821A4620: return "bear";
        case 0x821A4630: return "boss";
        case 0x821A4640: return "captain";
        case 0x821A4660: return "projectile";
        case 0x821A4670: return "strong";
        }
        return "";
    }

    // The player whose Crash (0) or ridden titan (1) this actor is, or -1.
    int Player(uint32_t actor, int* riding = nullptr)
    {
        if (actor)
            for (int i = 0; i < 4; i++)
                if (LoadBE32(PLAYERS + 16 + 4 * i) == actor)
                {
                    if (riding) *riding = i / 2;
                    return i % 2;
                }
        return -1;
    }

    bool Probe()
    {
        static const bool on = std::getenv("COTT_BEHAVIOR_PROBE") != nullptr;
        return on;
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
    bool Guest(uint32_t a) { return a >= 0x40000u && (a & 3) == 0; }

    const Graph* Find(uint32_t npc, std::string* name = nullptr)
    {
        const auto& graphs = Graphs();
        if (graphs.empty() || !Guest(npc))
            return nullptr;
        const uint32_t tree = LoadBE32(npc + 232);
        if (!Guest(tree))
            return nullptr;
        const uint64_t id = (uint64_t(LoadBE32(tree + 32)) << 32) | LoadBE32(tree + 36);
        const auto it = graphs.find(id);
        if (it == graphs.end())
            return nullptr;
        if (name) *name = it->second.titan;
        return &it->second.graph;
    }

    uint32_t Call(PPCContext& ctx, uint8_t* base, PPCFunc* f, uint32_t r3, uint32_t r4 = 0)
    {
        PPCContext call = ctx;
        call.r3.u64 = r3;
        call.r4.u64 = r4;
        f(call, base);
        return call.r3.u32;
    }

    uint32_t Virtual(PPCContext& ctx, uint8_t* base, uint32_t object, uint32_t offset, uint32_t r4 = 0)
    {
        PPCContext call = ctx;
        call.r3.u64 = object;
        call.r4.u64 = r4;
        const uint32_t target = LoadBE32(LoadBE32(object) + offset);
        (PPC_LOOKUP_FUNC(base, target))(call, base);
        return call.r3.u32;
    }

    uint32_t Message()
    {
        static uint32_t buffer = GuestAlloc(512);
        return buffer;
    }

    bool Position(uint32_t actor, V3& p, V3* forward = nullptr)
    {
        const uint32_t m = Guest(actor) ? LoadBE32(actor + 44) : 0;
        if (!Guest(m))
            return false;
        p = { LoadF(m + 48), LoadF(m + 52), LoadF(m + 56) };
        if (forward) *forward = { LoadF(m + 32), LoadF(m + 36), LoadF(m + 40) };
        return std::isfinite(p.x) && std::isfinite(p.y) && std::isfinite(p.z);
    }

    // Call with the lock held, before anything looks at a titan's brain. A titan that just spawned may have the address of
    // one that died or stayed behind in the last level: what was known about that one is void. Its fight tree already
    // runs before the first Think, so without this it began with the old one's attack.
    void Renew(uint32_t npc)
    {
        if (spawned.empty() || !Guest(npc) || !spawned.erase(LoadBE32(npc + 232)))
            return;
        brains.erase(npc);
        homes.erase(npc);
    }

    // The editor's "AI off" (and the game's own mojo rooms): the titan guards its spot in a tiny circle. Message 5
    // asks whether it guards, message 7 brings a point back into its circle: of two points on opposite sides of the
    // titan a circle under HELD_RADIUS can't hold either.
    bool Held(PPCContext& ctx, uint8_t* base, uint32_t actor, V3 me)
    {
        const uint32_t m = Message();
        Call(ctx, base, sub_820936E8, m, 5);
        *g_memory.Translate(m + 68) &= 0x7F;
        Call(ctx, base, sub_820902E0, actor, m);
        const bool guards = (*g_memory.Translate(m + 68) & 0x80) != 0;
        Call(ctx, base, sub_82093760, m);
        if (!guards)
            return false;
        for (float side : { HELD_RADIUS, -HELD_RADIUS })
        {
            Call(ctx, base, sub_820936E8, m, 7);
            StoreF(m + 44, me.x + side);
            StoreF(m + 48, me.y);
            StoreF(m + 52, me.z);
            Call(ctx, base, sub_820902E0, actor, m);
            const bool kept = std::abs(LoadF(m + 44) - me.x - side) < 0.05f && std::abs(LoadF(m + 52) - me.z) < 0.05f;
            Call(ctx, base, sub_82093760, m);
            if (kept)
                return false;
        }
        return true;
    }

    void Face(PPCContext& ctx, uint8_t* base, Brain& b, uint32_t actor, bool on)
    {
        if (b.faced && b.facing == on)
            return;
        b.faced = true;
        b.facing = on;
        const uint32_t m = Message();
        Call(ctx, base, sub_82097180, m, 2);
        uint8_t* flag = g_memory.Translate(m + 53);
        *flag = on ? uint8_t(*flag | 0x80) : uint8_t(*flag & 0x7F);
        Call(ctx, base, sub_82090268, actor, m);
        Call(ctx, base, sub_82097260, m);
    }

    void Walk(PPCContext& ctx, uint8_t* base, Brain& b, uint32_t npc, uint32_t actor, uint32_t target, V3 me, V3 crash, V3 home,
              Move move, float stop)
    {
        const uint32_t approach = LoadBE32(npc + 208);
        if (!Guest(approach))
            return;
        if (move == Move::None)
        {
            if (b.move != Move::None)
                Virtual(ctx, base, approach, 44, 0);
            b.move = move;
            return;
        }
        if (move == Move::Toward)
        {
            if (b.move != move)
                Call(ctx, base, sub_8213D590, approach, target);
            StoreF(approach + 60, std::max(0.0f, stop - 0.3f));      // Think stops it at `stop`
        }
        else if (move == Move::Home)
        {
            StoreF(approach + 44, home.x);
            StoreF(approach + 48, home.y);
            StoreF(approach + 52, home.z);
            StoreBE32(approach + 56, 2);
            StoreF(approach + 60, 0.0f);
        }
        else
        {
            float dx = me.x - crash.x, dz = me.z - crash.z, d = std::sqrt(dx * dx + dz * dz);
            if (d < 0.01f) { dx = 1; dz = 0; d = 1; }
            StoreF(approach + 44, me.x + dx / d * AWAY_STEP);
            StoreF(approach + 48, me.y);
            StoreF(approach + 52, me.z + dz / d * AWAY_STEP);
            StoreBE32(approach + 56, 2);
            StoreF(approach + 60, 0.0f);
        }
        StoreF(approach + 64, 1.0f);
        StoreBE32(approach + 68, 2);
        StoreBE32(approach + 72, 1);
        if (b.move == Move::None)
            Virtual(ctx, base, approach, 44, 1);
        b.move = move;
    }

    void Rest(PPCContext& ctx, uint8_t* base, Brain& b, uint32_t npc)
    {
        Walk(ctx, base, b, npc, 0, 0, {}, {}, {}, Move::None, 0);
        b.state = {};
        b.request = b.attacking = b.done = b.guarding = -1;
        b.lower = false;
        b.faced = false;
    }

    void EndGuard(Brain& b)
    {
        if (b.guarding < 0)
            return;
        if (!b.state.over)
            Finished(b.state, b.guarding);
        if (Probe())
            Log("[behavior] guard %d ends after %.2f s", b.guarding, b.now - b.pressed);
        b.guarding = -1;
    }

    bool Attack(const Brain& b, int node) { return node >= 0 && b.graph->nodes[node].kind == Kind::Attack; }

    bool InGuard(uint32_t node) { return node >= BLOCK && node <= BLOCK_LAST && (node < SHOVE || node > SHOVE_LAST); }

    const char* Name(Move m) { return m == Move::Toward ? "toward" : m == Move::Away ? "away" : m == Move::Home ? "home" : "stand"; }

    void Think(PPCContext& ctx, uint8_t* base, uint32_t manager, uint32_t npc, float dt)
    {
        Brain* known;
        {
            std::lock_guard<std::mutex> guard(lock);
            Renew(npc);
            std::string name;
            const Graph* graph = Find(npc, &name);
            if (!graph)
                return;
            known = &brains[npc];
            known->graph = graph;
            known->titan = name;
        }
        Brain& b = *known;
        b.now += dt;
        const uint32_t actor = LoadBE32(npc + 156);
        const uint32_t input = Virtual(ctx, base, npc, 108);
        const bool jacked = Guest(input) && *g_memory.Translate(input + 36) != 0;
        V3 me, forward, crash, home;
        uint32_t target = 0;
        float distance = 1e9f;
        const bool placed = Position(actor, me, &forward);
        if (placed)
        {
            std::lock_guard<std::mutex> guard(lock);
            const auto [at, fresh] = homes.emplace(npc, me);
            home = at->second;
            if (fresh)
            {
                own.erase(npc);
                if (auto it = spawning.find(actor); it != spawning.end())
                {
                    own[npc] = it->second;
                    spawning.erase(it);
                }
            }
            if (auto it = own.find(npc); it != own.end())
                b.graph = it->second;
            if (fresh && Probe())
                Log("[behavior] %08X spawned at %.2f %.2f %.2f", npc, me.x, me.y, me.z);
        }
        if (placed)
            for (uint32_t i = 0, n = LoadBE32(manager + 148); i < n && i < 4; i++)
            {
                const uint32_t who = LoadBE32(manager + 4 + 36 * i);
                V3 p;
                if (!Position(who, p))
                    continue;
                const float d = std::hypot(p.x - me.x, p.z - me.z);
                if (d < distance)
                {
                    distance = d;
                    target = who;
                    crash = p;
                }
            }
        Hits hit;
        uint32_t crashDoes = 0;
        {
            std::lock_guard<std::mutex> guard(lock);
            if (auto it = hits.find(actor); it != hits.end())
            {
                hit = it->second;
                hits.erase(it);
            }
            for (int i = 0; i < 2; i++)
                if (LoadBE32(PLAYERS + 16 + 4 * i) == target || LoadBE32(PLAYERS + 24 + 4 * i) == target)
                    crashDoes = moves[i][LoadBE32(PLAYERS + 24 + 4 * i) ? 1 : 0];
        }
        const char* why = !b.tree ? "not thinking" : jacked ? "jacked" : !target ? "no target" :
                          cott::cutscenes::Active() ? "cutscene" : Held(ctx, base, actor, me) ? "AI off" : nullptr;
        if (why)
        {
            Rest(ctx, base, b, npc);
            if (Probe())
            {
                static std::map<uint32_t, std::string> said;
                if (said[npc] != why)
                    Log("[behavior] %08X rests: %s", npc, why);
                said[npc] = why;
            }
            return;
        }
        // The attack in progress: over when the fight tree is back in Ground.
        const bool ground = b.node >= GROUND && b.node <= GROUND_LAST;
        b.done = -1;
        if (b.attacking >= 0)
        {
            if (!ground)
                b.left = true;
            else if (b.left || b.now - b.pressed > 1.0)
            {
                if (b.left)
                    Finished(b.state, b.attacking);
                if (b.left && !b.broken)
                    b.done = b.attacking;
                if (Probe())
                    Log("[behavior] %08X attack %d %s after %.2f s", npc, b.attacking,
                        !b.left ? "never started" : b.broken ? "interrupted" : "performed", b.now - b.pressed);
                b.attacking = -1;
                Call(ctx, base, sub_82115B58, LoadBE32(npc + 224), 0);
            }
        }
        static thread_local std::mt19937 rng{std::random_device{}()};
        const bool blocking = InGuard(b.node);
        if (b.guarding >= 0)
        {
            if (blocking)
                b.raised = true;
            else if (b.raised || b.now - b.pressed > 1.0)
                EndGuard(b);            // broken by a hit
        }
        World world;
        world.distance = distance;
        world.crashHome = std::hypot(crash.x - home.x, crash.z - home.z);
        const float toHome = std::hypot(home.x - me.x, home.z - me.z);
        if (b.move != Move::Home || !ground || toHome < b.nearest - 0.3f)
        {
            b.nearest = toHome;
            b.nearer = b.now;
        }
        else if (b.now - b.nearer > STUCK)
            b.gaveUp = b.now;
        world.home = b.now - b.gaveUp < STUCK_REST ? 0.0f : toHome;
        world.guarding = b.guarding;
        world.ready = (ground && b.attacking < 0 && b.guarding < 0) || (blocking && b.guarding >= 0);
        world.done = b.done;
        world.reeling = b.node >= HIT && b.node < HIT_LAST;
        world.hurt = hit.hurt;
        world.blocked = hit.blocked && blocking;
        world.crash = crashDoes;
        Order order = Step(*b.graph, b.state, dt, world, [] { return std::uniform_real_distribution<float>(0, 100)(rng); });
        if (Probe())
            for (int i = 0; i < int(b.graph->nodes.size()); i++)
                if (const Kind k = b.graph->nodes[i].kind; b.state.nodes[i].out &&
                    (k == Kind::Damage || k == Kind::GuardHit || k == Kind::Detect || k == Kind::Guard))
                    Log("[behavior] %08X signal %d %s", npc, i, k == Kind::Damage ? "damage" : k == Kind::GuardHit ? "guardhit" :
                        k == Kind::Detect ? "detect" : "guard over");
        b.request = -1;
        b.lower = order.lower;
        if (order.attack >= 0 && !Attack(b, order.attack))
        {
            order.move = Move::None;
            if (b.guarding >= 0)        // it is up already: from now on for this node
            {
                if (order.attack != b.guarding && !b.state.over)
                    Finished(b.state, b.guarding);
                b.guarding = order.attack;
                Started(b.state, b.guarding);
            }
            else
            {
                b.request = order.attack;
                b.asked = std::chrono::steady_clock::now();
            }
        }
        else if (order.attack >= 0)
        {
            // Stand and turn to Crash first (after walking away the titan has its back to him).
            const float len = std::hypot(forward.x, forward.z);
            const float dot = len > 0 && distance > 0 ? -((crash.x - me.x) * forward.x + (crash.z - me.z) * forward.z) /
                                                             (len * std::max(0.01f, distance)) : 1.0f;
            b.turning += dt;
            order.move = Move::None;
            if (dot >= FACING || b.turning > FACING_WAIT)
            {
                b.request = order.attack;
                b.asked = std::chrono::steady_clock::now();
            }
        }
        else
            b.turning = 0;
        if (b.attacking >= 0 || b.guarding >= 0)
            order.move = Move::None;
        // Arrived: stand and face Crash; go on once he is clearly further away again.
        if (order.move == Move::Toward && distance <= order.stop + (b.move == Move::None ? 0.5f : 0.0f))
            order.move = Move::None;
        const Move before = b.move;
        Walk(ctx, base, b, npc, actor, target, me, crash, home, order.move, order.stop);
        Face(ctx, base, b, actor, order.move == Move::None);
        if (Probe())
        {
            static std::map<uint32_t, double> last;
            if (before != b.move || std::abs(b.now - last[npc]) >= 0.5)
            {
                last[npc] = b.now;
                Log("[behavior] %08X t %.2f dist %.2f pos %.2f %.2f fwd %.2f %.2f node %u %s attack %d home %.2f", npc, b.now,
                    distance, me.x, me.z, forward.x, forward.z, b.node, Name(b.move), b.attacking, toHome);
            }
        }
    }
}

void Update(PPCContext& ctx, uint8_t* base, uint32_t manager, float dt)
{
    if (Probe())                        // where every enemy is, twice a second (tests/test_sight_de.py)
    {
        static double now = 0, last = -1;
        now += dt;
        if (now - last >= 0.5)
        {
            last = now;
            V3 crash, p, forward;
            const bool there = LoadBE32(manager + 148) && Position(LoadBE32(manager + 4), crash);
            for (uint32_t i = 0, n = LoadBE32(manager + 280); there && i < n && i < 20; i++)
                if (const uint32_t npc = LoadBE32(manager + 200 + 4 * i); Guest(npc) && Position(LoadBE32(npc + 156), p, &forward))
                {
                    int aware = -1;             // 0 unaware, 1 alert, 2 aware
                    for (uint32_t o = 160; o < 400 && aware < 0; o += 4)
                        if (const uint32_t part = LoadBE32(npc + o); Guest(part) && LoadBE32(part) == 0x82012AD4)
                            aware = int(LoadBE32(part + 68));
                    Log("[npc] %08X t %.1f pos %.2f %.2f dist %.2f aware %d crash %.2f %.2f fwd %.2f %.2f", npc, now, p.x, p.z,
                        std::hypot(p.x - crash.x, p.z - crash.z), aware, crash.x, crash.z, forward.x, forward.z);
                }
        }
    }
    if (Graphs().empty())
        return;
    const uint32_t count = LoadBE32(manager + 280);
    for (uint32_t i = 0; i < count && i < 20; i++)
    {
        const uint32_t npc = LoadBE32(manager + 200 + 4 * i);
        const uint32_t actor = Guest(npc) ? LoadBE32(npc + 156) : 0;
        if (Guest(actor) && (*g_memory.Translate(npc + 24) & 0x40) && !(*g_memory.Translate(actor + 52) & 0x40))
            Think(ctx, base, manager, npc, dt);
    }
}

int32_t Exit(uint32_t part, uint32_t node, uint32_t prev, int32_t found, bool goOn)
{
    if (Graphs().empty())
        return found;
    std::lock_guard<std::mutex> guard(lock);
    Renew(part);
    auto it = brains.find(part);
    if (it == brains.end())
        return found;
    Brain& b = it->second;
    b.node = node;
    if (Attack(b, b.attacking) && node >= LIGHT_NODE && node <= LIGHT_LAST)
    {
        // The full combo: on to the next step.
        const bool free = found <= 0 || uint32_t(found) == LIGHT_DONE;
        if (!goOn || !free || !b.entered || int(b.step) + 1 >= b.graph->nodes[b.attacking].last)
            return found;
        b.step++;
        b.entered = false;
        if (Probe())
            Log("[behavior] %08X on to combo step %u", part, b.step + 1);
        return EXIT_LIGHT;
    }
    const bool blocking = InGuard(node);
    if (blocking && (uint32_t(found) == SHOVE_IDLE || uint32_t(found) == SHOVE_BLOCKED || uint32_t(found) == DODGE))
        found = -1;                     // the game's AI shoves by itself; here only the graph attacks
    const bool asked = b.request >= 0 && b.attacking < 0 &&
                       std::chrono::steady_clock::now() - b.asked <= std::chrono::milliseconds(300);
    if (found > 0 || (!blocking && (node < GROUND || node > GROUND_LAST)))
        return found;
    if (blocking)
    {
        if (b.guarding < 0 || (!asked && !b.lower))
            return found;
        EndGuard(b);
        return GUARD_LEAVE;             // attacks start from Ground, right after
    }
    if (!asked)
        return found;
    const Node& wanted = b.graph->nodes[b.request];
    b.pressed = b.now;
    Started(b.state, b.request);
    if (wanted.kind == Kind::Guard)
    {
        b.guarding = b.request;
        b.request = -1;
        b.raised = b.lower = false;
        if (Probe())
            Log("[behavior] %08X guard %d up from node %u / %u", part, b.guarding, node, prev);
        return EXIT_BLOCK;
    }
    b.attacking = b.request;
    b.request = -1;
    b.left = b.broken = b.entered = false;
    b.step = uint32_t(std::max(1, wanted.first) - 1);
    if (Probe())
        Log("[behavior] %08X attack %d (%s) from node %u / %u", part, b.attacking, wanted.attack.c_str(), node, prev);
    const std::string& kind = wanted.attack;
    return kind == "heavy" ? EXIT_HEAVY : kind == "special" ? EXIT_SPECIAL : kind == "guard" ? EXIT_GUARD : EXIT_LIGHT;
}

uint32_t Enter(uint32_t part, uint32_t node)
{
    if (Graphs().empty())
        return node;
    std::lock_guard<std::mutex> guard(lock);
    Renew(part);
    auto it = brains.find(part);
    if (it == brains.end())
        return node;
    Brain& b = it->second;
    if (Probe() && (b.attacking >= 0 || b.guarding >= 0))
        Log("[behavior] %08X enters %u", part, node);
    if (b.attacking < 0)
        return node;
    if (node == LIGHT || node == SINGLE || node == COMBO)
    {
        b.entered = true;
        return SINGLE;
    }
    if (node >= HIT && node < HIT_LAST)
        b.broken = true;
    return node;
}

uint32_t ComboStep(uint32_t part)
{
    if (Graphs().empty())
        return 0;
    std::lock_guard<std::mutex> guard(lock);
    Renew(part);
    auto it = brains.find(part);
    return it != brains.end() && Attack(it->second, it->second.attacking) &&
           it->second.graph->nodes[it->second.attacking].last > 0 ? it->second.step : 0;
}
}

// An objective spawns an enemy: does it have radiuses of its own?
PPC_FUNC(sub_82210F80)
{
    using namespace cott::behavior;
    const uint32_t step = ctx.r3.u32;
    __imp__sub_82210F80(ctx, base);
    if (Graphs().empty() || Spawns().empty())
        return;
    const uint32_t actor = LoadBE32(step + 12);
    if (!Guest(actor))
        return;
    const auto it = Spawns().find((uint64_t(LoadBE32(step + 60)) << 32) | LoadBE32(step + 64));
    std::lock_guard<std::mutex> guard(lock);
    spawning.erase(actor);
    if (it != Spawns().end())
        spawning[actor] = &it->second;
    if (Probe())
        Log("[behavior] spawned actor %08X: %s radiuses", actor, it != Spawns().end() ? "its own" : "its titan's");
}

// Walking to an actor: the game takes for granted that it has an aim point. While a level starts Crash loses his for some
// frames; the game's own AI never walks that early, a graph does. Wait until it is there.
PPC_FUNC(sub_8213D3C0)
{
    const uint32_t approach = ctx.r3.u32;
    if (LoadBE32(approach + 56) == 1)
        if (const uint32_t point = LoadBE32(approach + 40); !cott::behavior::Guest(point) || !LoadBE32(point))
            return;
    __imp__sub_8213D3C0(ctx, base);
}

// Every titan that spawns gets its fight tree's name once: what is known about the last one at this address is void.
PPC_FUNC(sub_82119D28)
{
    using namespace cott::behavior;
    const uint32_t tree = ctx.r3.u32;
    __imp__sub_82119D28(ctx, base);
    cott::species::Spawned(tree);
    if (Graphs().empty())
        return;
    std::lock_guard<std::mutex> guard(lock);
    spawned.insert(tree);
}

// Crash hits a titan (also with the titan he rides).
PPC_FUNC(sub_82113470)
{
    using namespace cott::behavior;
    const uint32_t self = ctx.r3.u32, actor = ctx.r4.u32, message = ctx.r5.u32;
    const bool hit = !Graphs().empty() && LoadBE32(message + 4) == 12 && LoadBE32(message + 16) == 0 &&
                     (*g_memory.Translate(self + 24) & 0x40);
    const float reacts = LoadBE32(message + 4) == 12 && LoadBE32(message + 16) == 0 ? cott::projectiles::Hit(message) : 0;
    PPCContext after = ctx;
    __imp__sub_82113470(ctx, base);
    if (const uint32_t got = reacts > 0 ? LoadBE32(self + 244) : 0; got && LoadBE32(got + 20) == 0)
    {
        // The shot's Strength got it through; the reaction goes by its Knockback: +32 the strength, +24 how hard a hit that is.
        uint32_t bits;
        std::memcpy(&bits, &reacts, 4);
        StoreBE32(got + 32, bits);
        after.r3.u64 = self;
        after.f1.f64 = reacts;
        sub_8210FC38(after, base);
        StoreBE32(got + 24, after.r3.u32);
    }
    const uint32_t info = hit ? LoadBE32(self + 244) : 0;
    if (!info)
        return;
    const uint32_t result = LoadBE32(info + 20), by = LoadBE32(info + 64);
    if (Probe())
        Log("[behavior] hit on %08X by %08X (player %d) result %u damage %.1f", actor, by, Player(by), result, LoadF(info + 36));
    if (Player(by) < 0 || Player(actor) >= 0 || result > 1)
        return;
    std::lock_guard<std::mutex> guard(lock);
    if (hits.size() > 100)
        hits.clear();                   // titans without a graph
    (result == 0 ? hits[actor].hurt : hits[actor].blocked) = true;
}

// Every fight tree, once a step: note what Crash is doing.
PPC_FUNC(sub_820A0160)
{
    using namespace cott::behavior;
    if (!Moves().empty())
    {
        const uint32_t player = ctx.r3.u32, actor = LoadBE32(player + 16);
        int riding = 0;
        const int who = Player(actor, &riding);
        const uint32_t npc = who >= 0 ? LoadBE32(player + 48) : 0;
        // A titan's tree has a second player for the states on top (poisoned, burning): not that one.
        if (Guest(npc) && (riding ? Guest(LoadBE32(npc + 232)) && LoadBE32(LoadBE32(npc + 232) + 28) == player :
                                    LoadBE32(player + 40) == CRASH_EXITS))
        {
            const uint32_t record = LoadBE32(player + 72);
            const uint32_t index = Guest(record) ? LoadBE32(record + 32) & 0xFFFF : 0;
            const auto tree = Moves().find(riding ? TreeName(LoadBE32(player + 40)) : "crash");
            uint32_t bits = 0;
            if (tree != Moves().end())
                if (auto it = tree->second.find(index); it != tree->second.end())
                    bits = it->second;
            std::lock_guard<std::mutex> guard(lock);
            if (Probe() && moves[who][riding] != bits)
                Log("[behavior] Crash %d %s: record %u, does %u", who, riding ? "riding" : "on foot", index, bits);
            moves[who][riding] = bits;
        }
    }
    __imp__sub_820A0160(ctx, base);
}

// The tree starts and stops as always (that also makes and clears its tasks); only its steps are left out.
PPC_FUNC(sub_8209BC08)
{
    using namespace cott::behavior;
    const uint32_t npc = LoadBE32(ctx.r5.u32 + 36);
    bool ours = false, ran = false;
    if (!Graphs().empty() && npc)
    {
        std::lock_guard<std::mutex> guard(lock);
        Renew(npc);
        ours = Find(npc) != nullptr;
        if (auto it = brains.find(npc); ours || it != brains.end())
        {
            Brain& b = brains[npc];
            if (b.behaviour != ctx.r5.u32)
                b = {};
            b.behaviour = ctx.r5.u32;
            ran = b.native;
            b.native = !ours;
            b.tree = ours;
        }
    }
    if (ours && ran)
        __imp__sub_8209AE10(ctx, base);     // stepped before the fight tree had its name: end what it began
    if (!ours)
        __imp__sub_8209BC08(ctx, base);
}

PPC_FUNC(sub_8209AE10)
{
    using namespace cott::behavior;
    if (!Graphs().empty())
    {
        std::lock_guard<std::mutex> guard(lock);
        if (auto it = brains.find(LoadBE32(ctx.r5.u32 + 36)); it != brains.end())
            it->second.tree = it->second.native = false;
    }
    __imp__sub_8209AE10(ctx, base);
}
