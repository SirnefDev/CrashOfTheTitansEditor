// Crash of the Titans editor: custom titans' projectile motion (tools/cotlib/customtitan.py, docs/RESEARCH.md §39).
//
// The game moves a fired projectile from its velocity: the object at actor +28 -> +172, velocity at +112 (the game
// copies it to +272 each update). Verified in game 2026-12-18 (Definitive Edition, L1_E1):
//   - the game ignores EnableGravity / SetFrozen / SetObjectScale for projectiles in flight;
//   - a projectile moved only by Teleport never hits anything, and one launched at speed 0 goes at rest for good;
//   - a projectile launched moving takes a new velocity written at +112, and still hits (stops on Spike).
// So the custom titans' shot helpers (customtitan.SHOT_HELPERS) steer it through CPhysicsBehaviour::Teleport with a
// marker: Teleport(tovector(1e30, code, value)), code 1, 2, 3 = velocity x, y, z (world units / s); the velocity is
// written on code 3. Any other Teleport goes to the game.
#include "projectiles.h"
#include "species.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include <cstring>
#include <cstdlib>
#include <atomic>
#include <mutex>
#include <vector>

extern "C" PPC_FUNC(__imp__sub_82142338);  // CPhysicsBehaviour::Teleport(this, vector by value in r4/r5)
extern "C" PPC_FUNC(__imp__sub_8212E378);  // Lua CProjectileLauncherBehaviour::SetProjectileLinearLaunchSpeed(this, f1)
extern "C" PPC_FUNC(__imp__sub_820B6F50);  // CRadialFloorEffectAction: spawn (this; +8 its track, +36 the centre)
extern "C" PPC_FUNC(__imp__sub_820AC990);  // floor effects: where (action, actor, out position) -> effectTarget used
extern "C" PPC_FUNC(__imp__sub_82139328);  // Lua CTargetingBehaviour::SetMaxTargetingTurnRate(this, f1)
extern "C" PPC_FUNC(__imp__sub_8213A398);  // CTargetingBehaviour::SetTarget(this, actor r4) (what Lua SetTarget calls)
extern "C" PPC_FUNC(__imp__sub_821422F0);  // CPhysicsBehaviour dont_slide_downhill_state setter (this, bool r4)
extern "C" PPC_FUNC(__imp__sub_82142318);  // CPhysicsBehaviour is_bouncy_state setter
extern "C" PPC_FUNC(__imp__sub_82143D48);  // CPhysicsBehaviour gravity_enabled_state setter (also the live gravity)

namespace
{
    constexpr uint32_t ACTOR = 96;               // CPhysicsBehaviour -> its actor
    constexpr uint32_t MOTION_LIST = 28, MOTION = 172, VELOCITY = 112;
    float g_pending[3];

    float AsFloat(uint32_t bits)
    {
        float f;
        memcpy(&f, &bits, 4);
        return f;
    }

    uint32_t Bits(float f)
    {
        uint32_t b;
        memcpy(&b, &f, 4);
        return b;
    }

    uint8_t LoadBE8(uint32_t guest)
    {
        return *reinterpret_cast<uint8_t*>(g_memory.Translate(guest));
    }

    void StoreBE8(uint32_t guest, uint8_t value)
    {
        *reinterpret_cast<uint8_t*>(g_memory.Translate(guest)) = value;
    }

    bool Guest(uint32_t a)
    {
        return a >= 0x40000000u && a < 0xBFFF0000u && (a & 3) == 0;
    }

    std::atomic<uint32_t> g_lockLauncher{0};

    // The locks of the special that is firing, one per lock (the same enemy may be there twice).
    struct Locked
    {
        uint32_t actor, type;    // the actor and its vtable (still the same object?)
        uint32_t position[3];    // where it was last seen (float bits)
    };
    std::mutex g_lockedMutex;
    std::vector<Locked> g_locked;
    thread_local int g_piece = -1;       // the lock-on piece being placed right now
    thread_local bool g_pieceOnlyLocked = false, g_pieceOnlyFree = false;

    // An actor's position: its matrix at +44, row 3 (what the floor-effect tracks read).
    bool ActorPosition(uint32_t actor, uint32_t out[3])
    {
        if (!Guest(actor))
            return false;
        uint32_t matrix = LoadBE32(actor + 44);
        if (!Guest(matrix))
            return false;
        for (int i = 0; i < 3; i++)
            out[i] = LoadBE32(matrix + 48 + 4 * i);
        return true;
    }

    uint32_t TargetList(uint32_t& begin, uint32_t& end)
    {
        begin = end = 0;
        uint32_t L = g_lockLauncher.load();
        if (!Guest(L))
            return 0;
        uint32_t T = LoadBE32(L + 216);
        if (!Guest(T))
            return 0;
        begin = LoadBE32(T + 4);
        end = LoadBE32(T + 8);
        if (!Guest(begin) || end < begin || end - begin > 24 * 64)
            return begin = end = 0;
        return T;
    }

    void Command(uint32_t physics, int code, float value)
    {
        if (code >= 1 && code <= 3)
            g_pending[code - 1] = value;
        if (code != 3 || !Guest(physics))
            return;
        uint32_t actor = LoadBE32(physics + ACTOR);
        if (!Guest(actor))
            return;
        uint32_t list = LoadBE32(actor + MOTION_LIST);
        if (!Guest(list))
            return;
        uint32_t motion = LoadBE32(list + MOTION);
        if (!Guest(motion))
            return;
        for (int i = 0; i < 3; i++)
            StoreBE32(motion + VELOCITY + 4 * i, Bits(g_pending[i]));
        if (std::getenv("COTT_PROJ_LOG"))
            Log("[cott] projectile %08X velocity %.2f %.2f %.2f", actor, g_pending[0], g_pending[1], g_pending[2]);
    }
}

// Codes 5, 6, 7 (value 0 / 1): a shot's own physics, through the game's template setters - bouncy, don't slide
// downhill, gravity enabled (projectile key settings, docs/RESEARCH.md §49).
PPC_FUNC(sub_82142338)
{
    float x = AsFloat(uint32_t(ctx.r4.u64 >> 32));
    if (x > 1e29f)
    {
        int code = int(AsFloat(uint32_t(ctx.r4.u64)) + 0.5f);
        float value = AsFloat(uint32_t(ctx.r5.u64 >> 32));
        if (code >= 5 && code <= 7)
        {
            uint32_t physics = ctx.r3.u32;
            if (!Guest(physics))
                return;
            PPCContext saved = ctx;
            ctx.r4.u64 = value > 0.5f ? 1 : 0;
            if (code == 5)
                __imp__sub_82142318(ctx, base);
            else if (code == 6)
                __imp__sub_821422F0(ctx, base);
            else
                __imp__sub_82143D48(ctx, base);
            ctx = saved;
            if (std::getenv("COTT_PROJ_LOG"))
                Log("[cott] projectile physics %08X code %d = %d (flags %02X %02X)", physics, code, value > 0.5f,
                    LoadBE8(physics + 244), LoadBE8(physics + 245));
            return;
        }
        Command(ctx.r3.u32, code, value);
        return;
    }
    __imp__sub_82142338(ctx, base);
}

// Per-shot launcher settings (customtitan SHOT_HELPERS, docs/RESEARCH.md §48). CProjectileLauncherBehaviour fields
// (from their template setters): +296 projectile type (LOB 0, LINEAR 1, DROP 2), +320 linear launch speed
// (SetProjectileLinearLaunchSpeed), +324 lob arc (SetProjectileLaunchLobArc), +336 seconds a shot stays active,
// +340 flags (0x80 track ground, 0x40 stop on dealing damage). Lua has no setter for type / lifetime / flags, so
// SetProjectileLinearLaunchSpeed(-(1e6 + code * 1000 + value)) is a command: code 1 type, 2 track ground (0/1),
// 3 stop on damage (0/1), 4 lifetime in tenths of a second, 10 this launcher is the lock-on one, 11 empty its locked-
// target list, 12 cancel the lock phase (lock-on special, §50). Any other value goes to the game.
PPC_FUNC(sub_8212E378)
{
    double v = ctx.f1.f64;
    if (v < -999999.0 && v > -1e7 && Guest(ctx.r3.u32))
    {
        int raw = int(-v - 1e6 + 0.5);
        int code = raw / 1000, value = raw % 1000;
        uint32_t L = ctx.r3.u32;
        switch (code)
        {
        case 1: StoreBE32(L + 296, uint32_t(value)); break;
        case 2: StoreBE8(L + 340, uint8_t((LoadBE8(L + 340) & ~0x80) | (value ? 0x80 : 0))); break;
        case 3: StoreBE8(L + 340, uint8_t((LoadBE8(L + 340) & ~0x40) | (value ? 0x40 : 0))); break;
        case 4: StoreBE32(L + 336, Bits(value / 10.0f)); break;
        case 10: g_lockLauncher.store(L); break;   // the lock-on launcher (customtitan LOCK_HELPERS)
        case 11: cott::projectiles::ClearLocks(); break;
        case 13: cott::projectiles::ForgetLocks(); break;   // the lock-on special is over
        case 12: cott::species::CancelLock(); break;     // lock phase: the special isn't charged
        }
        if (std::getenv("COTT_PROJ_LOG"))
            Log("[cott] launcher %08X set %d=%d (type %u speed %.2f lob %.3f life %.2f flags %02X)", L, code, value,
                LoadBE32(L + 296), AsFloat(LoadBE32(L + 320)), AsFloat(LoadBE32(L + 324)),
                AsFloat(LoadBE32(L + 336)), LoadBE8(L + 340));
        return;
    }
    __imp__sub_8212E378(ctx, base);
}

uint32_t cott::projectiles::LockCount()
{
    uint32_t b, e;
    return TargetList(b, e) ? (e - b) / 24 : 0;
}

void cott::projectiles::RequestLock()
{
    uint32_t b, e;
    if (uint32_t T = TargetList(b, e))
        StoreBE8(T + 32, uint8_t(LoadBE8(T + 32) | 0x20));
}

void cott::projectiles::ClearLocks()
{
    uint32_t b, e;
    if (uint32_t T = TargetList(b, e))
        StoreBE32(T + 8, b);
}

// SetMaxTargetingTurnRate(-(1e6 + i)): the titan's current target becomes lock i's enemy (i >= the number of locks:
// none), through the game's own SetTarget. Any other value goes to the game.
PPC_FUNC(sub_82139328)
{
    double v = ctx.f1.f64;
    if (v < -999999.0 && v > -1999999.0)
    {
        uint32_t i = uint32_t(-v - 1e6 + 0.5), b, e, actor = 0;
        if (TargetList(b, e) && b + 24 * i < e)
            actor = LoadBE32(b + 24 * i + 16);
        PPCContext saved = ctx;
        ctx.r4.u64 = Guest(actor) ? actor : 0;
        __imp__sub_8213A398(ctx, base);
        ctx = saved;
        if (std::getenv("COTT_PROJ_LOG"))
            Log("[cott] lock target %u -> actor %08X", i, actor);
        return;
    }
    __imp__sub_82139328(ctx, base);
}

void cott::projectiles::PruneLocks()
{
    uint32_t b, e;
    uint32_t T = TargetList(b, e);
    if (!T)
        return;
    uint32_t out = b;
    for (uint32_t at = b; at < e; at += 24)
    {
        if (!Guest(LoadBE32(at + 16)))
            continue;
        if (out != at)
            for (int i = 0; i < 24; i += 4)
                StoreBE32(out + i, LoadBE32(at + i));
        out += 24;
    }
    if (out != e)
        StoreBE32(T + 8, out);
}

void cott::projectiles::SnapshotLocks()
{
    std::lock_guard<std::mutex> guard(g_lockedMutex);
    g_locked.clear();
    uint32_t b, e;
    if (!TargetList(b, e))
        return;
    for (uint32_t at = b; at < e; at += 24)
    {
        Locked l{ LoadBE32(at + 16), 0, {} };
        if (!ActorPosition(l.actor, l.position))
            continue;
        l.type = LoadBE32(l.actor);
        g_locked.push_back(l);
    }
}

void cott::projectiles::ForgetLocks()
{
    std::lock_guard<std::mutex> guard(g_lockedMutex);
    g_locked.clear();
}

// Lock-on Ground Trail / Ground Radius pieces (customtitan.lock_pieces). The game places a piece at "the titan's
// current target" as it spawns, which depends on what ran first in that tick; so a lock-on piece carries its number in
// its offset's height instead (1000 + k; 2000 + k: only with locks; 3000 + k: only without) and goes to lock
// k mod locks. With no locks it stays the ordinary piece the record describes.
PPC_FUNC(sub_820B6F50)
{
    uint32_t track = LoadBE32(ctx.r3.u32 + 8);
    float mark = Guest(track) ? AsFloat(LoadBE32(track + 48)) : 0.0f;
    if (!(mark >= 1000.0f && mark < 4000.0f))
    {
        __imp__sub_820B6F50(ctx, base);
        return;
    }
    int n = int(mark + 0.5f);
    g_piece = n % 1000;
    g_pieceOnlyLocked = n / 1000 == 2;
    g_pieceOnlyFree = n / 1000 == 3;
    uint32_t height = LoadBE32(track + 48);
    StoreBE32(track + 48, 0);
    __imp__sub_820B6F50(ctx, base);
    StoreBE32(track + 48, height);
    g_piece = -1;
}

PPC_FUNC(sub_820AC990)
{
    constexpr uint32_t AT_POINT = 0, NOWHERE = 11;    // results: a position as is / nothing spawns
    int piece = g_piece;
    uint32_t actor = ctx.r4.u32, out = ctx.r5.u32;
    if (piece < 0)
    {
        __imp__sub_820AC990(ctx, base);
        return;
    }
    bool log = std::getenv("COTT_PROJ_LOG") != nullptr;
    std::lock_guard<std::mutex> guard(g_lockedMutex);
    if (g_locked.empty() ? g_pieceOnlyLocked : g_pieceOnlyFree)
    {
        ctx.r3.u64 = NOWHERE;
        return;
    }
    if (g_locked.empty())
    {
        __imp__sub_820AC990(ctx, base);
        if (log)
            Log("[cott] piece %d: no locks, ordinary spot (%u)", piece, ctx.r3.u32);
        return;
    }
    size_t which = size_t(piece) % g_locked.size();
    Locked& l = g_locked[which];
    uint32_t now[3];
    if (LoadBE32(l.actor) == l.type && ActorPosition(l.actor, now))
        memcpy(l.position, now, sizeof now);          // else (gone): where it was last seen
    for (int i = 0; i < 3; i++)
        StoreBE32(out + 4 * i, l.position[i]);
    if (log)
        Log("[cott] piece %d: titan %08X, lock %d of %d -> actor %08X at %.2f %.2f %.2f", piece, actor, int(which),
            int(g_locked.size()), l.actor, AsFloat(l.position[0]), AsFloat(l.position[1]), AsFloat(l.position[2]));
    ctx.r3.u64 = AT_POINT;
}
