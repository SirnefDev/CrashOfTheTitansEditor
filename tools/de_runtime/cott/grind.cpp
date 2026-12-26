// Crash of the Titans editor: mask grind volumes (Add > Mask Grind Zone), RESEARCH section 60.
//
// The game makes Crash mask grind by the floor's surface: on one whose slide friction is below 0 (rock_slide,
// metal_slide, ...) he hops onto Aku Aku and can't get off until the surface ends. A volume makes every floor inside
// it such a surface: the contact handler gets the game's own slide surface instead of the floor's.
// Where he leaves the volume the floor is "stop_sliding" for a moment, as the levels do after their slides: on an
// ordinary floor he would stay on the mask.
// Read from <mod>/cott/grind.txt (core.write_grinds): level, surface, centre, half size, three axes.
//
// Game facts used:
//   sub_821457E0(physics, contact) files a contact under floor / wall / ceiling (physics+176). contact+72 = normal,
//   +120 = its surface; physics+96 = the actor, actor+44 = its matrix (row 3 at +48).
//   Surfaces (script/surfacedata.lua): count at 0x8249E098, table at 0x8249E094, 44 bytes each, +24 slide friction.
//   The level files' surface numbers are one higher than the table's.

#include "../diagnostics.h"
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include "../platform/platform.h"

#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

extern "C" PPC_FUNC(__imp__sub_821457E0);

namespace
{
    constexpr uint32_t MANAGERS = 0x824A7A24, LEVEL_INDEX = 24, LEVELS = 156, LEVEL_COUNT = 316, LEVEL_NAME = 32;
    constexpr uint32_t SURFACES = 0x8249E094, SURFACE_COUNT = 0x8249E098, SURFACE_SIZE = 44, SLIDE_FRICTION = 24;
    constexpr uint32_t STOP_SLIDING = 48;
    constexpr int STOP_CONTACTS = 60;   // floor contacts after the volume that stop him (about a second)
    constexpr float FLOOR = 0.35f;      // the normal's height from which a contact is ground (about 70 degrees)
    constexpr float LIFT = 0.5f;        // a box placed on the floor starts exactly at Crash's feet

    struct Zone
    {
        std::string level;
        uint32_t surface = 0;
        float center[3], half[3], axes[9];

        bool Contains(const float p[3]) const
        {
            for (int a = 0; a < 3; a++)
            {
                float d = 0;
                for (int i = 0; i < 3; i++)
                    d += (p[i] - center[i]) * axes[3 * a + i];
                if (std::abs(d) > half[a])
                    return false;
            }
            return true;
        }
    };

    std::vector<Zone> ReadZones()
    {
        std::vector<Zone> zones;
        for (const vfs::ModInfo& mod : vfs::Mods())
        {
            std::ifstream in(mod.root / "cott" / "grind.txt");
            for (std::string line; std::getline(in, line);)
            {
                std::istringstream row(line);
                Zone z;
                row >> z.level >> z.surface;
                for (float& v : z.center) row >> v;
                for (float& v : z.half) row >> v;
                for (float& v : z.axes) row >> v;
                if (row)
                    zones.push_back(z);
            }
        }
        if (!zones.empty())
            Log("[cott] mask grind zones: %zu", zones.size());
        return zones;
    }

    float LoadF(uint32_t a)
    {
        uint32_t bits = LoadBE32(a);
        float f;
        memcpy(&f, &bits, 4);
        return f;
    }

    bool InLevel(const std::string& name)
    {
        const int32_t index = int32_t(LoadBE32(MANAGERS + LEVEL_INDEX));
        const uint32_t count = LoadBE32(MANAGERS + LEVEL_COUNT);
        if (index < 0 || uint32_t(index) >= count || count > (LEVEL_COUNT - LEVELS) / 4)
            return false;
        const uint32_t level = LoadBE32(MANAGERS + LEVELS + 4 * index);
        const uint32_t text = level ? LoadBE32(level + LEVEL_NAME) : 0;
        return text && plat::CompareNoCase(reinterpret_cast<const char*>(g_memory.Translate(text)), name.c_str()) == 0;
    }

    std::unordered_map<uint32_t, int> g_leaving;    // actors that were in a volume: stopping contacts left

    // The surface this contact should have, or 0 to leave it alone.
    uint32_t NewSurface(const std::vector<Zone>& zones, uint32_t physics, uint32_t contact)
    {
        const float n[3] = { LoadF(contact + 72), LoadF(contact + 76), LoadF(contact + 80) };
        const float length = std::sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
        const uint32_t actor = LoadBE32(physics + 96), matrix = actor ? LoadBE32(actor + 44) : 0;
        if (!matrix || length < 1e-6f || std::abs(n[1]) < FLOOR * length)
            return 0;
        const float at[3] = { LoadF(matrix + 48), LoadF(matrix + 52) + LIFT, LoadF(matrix + 56) };
        for (const Zone& z : zones)
        {
            if (!z.Contains(at) || !InLevel(z.level))
                continue;
            const uint32_t table = LoadBE32(SURFACES), old = LoadBE32(contact + 120);
            if (!table || z.surface >= LoadBE32(SURFACE_COUNT))
                return 0;
            if (old == table + STOP_SLIDING * SURFACE_SIZE)     // the level says: slides end here
                return 0;
            const uint32_t slide = table + z.surface * SURFACE_SIZE;
            g_leaving[actor] = STOP_CONTACTS;
            static const bool probe = std::getenv("COTT_GRIND_PROBE") != nullptr;
            static unsigned seen = 0;
            if (probe && seen++ % 60 == 0)
                Log("[cott] grind: actor %08X at %.2f %.2f %.2f normal %.2f %.2f %.2f surface %d -> %u (slide friction %.2f)",
                    actor, at[0], at[1] - LIFT, at[2], n[0], n[1], n[2],
                    old ? int(old - table) / int(SURFACE_SIZE) : -1, z.surface, LoadF(slide + SLIDE_FRICTION));
            return slide;
        }
        auto it = g_leaving.find(actor);
        if (it == g_leaving.end())
            return 0;
        if (--it->second <= 0)
            g_leaving.erase(it);
        const uint32_t table = LoadBE32(SURFACES), old = LoadBE32(contact + 120);
        if (!table || (old && LoadF(old + SLIDE_FRICTION) < 0))     // the level's own slide goes on
            return 0;
        return table + STOP_SLIDING * SURFACE_SIZE;
    }
}

// A contact reaches a body's physics.
PPC_FUNC(sub_821457E0)
{
    static const std::vector<Zone> zones = ReadZones();
    const uint32_t contact = ctx.r4.u32;
    const uint32_t surface = zones.empty() ? 0 : NewSurface(zones, ctx.r3.u32, contact);
    if (!surface)
    {
        __imp__sub_821457E0(ctx, base);
        return;
    }
    const uint32_t old = LoadBE32(contact + 120);
    StoreBE32(contact + 120, surface);
    __imp__sub_821457E0(ctx, base);
    StoreBE32(contact + 120, old);
}
