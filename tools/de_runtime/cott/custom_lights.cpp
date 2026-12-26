// Crash of the Titans editor: the light sources of custom levels, for the characters (custom_lights.h).
//
// A custom level's lights are baked into its geometry by the editor (tools/cotlib/lighting.py); the game's
// characters aren't lit by the level's geometry but by lights of the game's light manager (manager 8), the ones the
// projectiles' proximity lighting uses (CProximityLightingBehaviour: Eelectric's shot lights Crash blue). This puts
// one such light at each light source of the custom level being played.
//
// Game facts used (reverse-engineered from the recompiled code, docs/RESEARCH.md section 29):
//   the light manager = manager 8 (managers 0x824A7A24 + (8 + 7) * 4), 80 slots, slot i's light at +((i + 6) * 4);
//   sub_82221FE0(manager) -> a new light's slot (or > 79), sub_82221E78(manager, slot) frees it;
//   a light (108 bytes): +17 on, +20 colour ARGB, +92 / +96 / +100 attenuation a0 / a1 / a2
//   (1 / (a0 + a1 d + a2 d^2)), +104 range; sub_822F60B8(light, argb) sets the colour, sub_822F6108(light, on),
//   sub_822F6A80(light, f3 = a2) the attenuation (each tells the renderer), vtable +32 the position (r4 = vec3).
//   The bound lights (the first 4 on, as hardware lights 4-7) reach the characters' pixel shaders as their
//   ProximityLightPos / Colour / Param constants (game/shaders/*fp: palsimpleshaderunlit, palfurshaderlit, ...).
//   The level's rooms use unlit shaders without them, so these lights only light characters and props.

#include "custom_lights.h"
#include "../diagnostics.h"
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include "../platform/platform.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

PPC_EXTERN_FUNC(sub_82221FE0);  // light manager: new light -> slot
PPC_EXTERN_FUNC(sub_82221E78);  // light manager: free slot
PPC_EXTERN_FUNC(sub_822F60B8);  // light: colour (ARGB)
PPC_EXTERN_FUNC(sub_822F6108);  // light: on / off
PPC_EXTERN_FUNC(sub_822F6A80);  // light: attenuation (a2 in f3)

namespace cott::custom_lights
{
    namespace
    {
        constexpr uint32_t MANAGERS = 0x824A7A24, LEVEL_INDEX = 24, LEVELS = 156, LEVEL_COUNT = 316, LEVEL_NAME = 32;
        constexpr uint32_t LIGHT_MANAGER = 8, SLOTS = 80;
        constexpr uint32_t NODE_IN_GAME = 630, NODE_HUB = 575, NODE_LOADING_HUB = 573, NODE_MAIN_MENU = 70;
        constexpr uint32_t L_ON = 17, L_A0 = 92, L_A1 = 96, L_RANGE = 104;

        struct Light
        {
            std::string level;
            float x, y, z, r, g, b, strength, range;
        };

        struct Placed
        {
            uint32_t slot, light, pos;      // slot, light object, guest vec3 of its position
        };

        bool g_loaded = false;
        std::vector<Light> g_lights;
        std::vector<Placed> g_placed;
        uint32_t g_manager = 0;             // the light manager the placed lights are in
        int32_t g_level = -1;               // the level they're for
        bool g_playing = false;             // a level is being played (not the episode screen / menus)

        std::string Trim(const std::string& s)
        {
            size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
            return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
        }

        // <mod>/cott/custom_lights.txt: level, x, y, z, r, g, b (0..1), strength, range (tab separated).
        void Load()
        {
            if (g_loaded)
                return;
            g_loaded = true;
            for (const vfs::ModInfo& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "custom_lights.txt");
                for (std::string line; in && std::getline(in, line);)
                {
                    if (Trim(line).empty() || line[0] == '#')
                        continue;
                    std::vector<std::string> f;
                    std::stringstream stream(line);
                    for (std::string field; std::getline(stream, field, '\t');)
                        f.push_back(Trim(field));
                    if (f.size() < 9)
                        continue;
                    Light l;
                    l.level = f[0];
                    float* v[] = { &l.x, &l.y, &l.z, &l.r, &l.g, &l.b, &l.strength, &l.range };
                    for (int i = 0; i < 8; i++)
                        *v[i] = float(atof(f[i + 1].c_str()));
                    g_lights.push_back(l);
                }
            }
            if (!g_lights.empty())
                Log("[cott] custom level lights: %zu", g_lights.size());
        }

        uint32_t Manager(uint32_t m) { return LoadBE32(MANAGERS + (m + 7) * 4); }

        std::string LevelName(int32_t index)
        {
            uint32_t count = LoadBE32(MANAGERS + LEVEL_COUNT);
            if (index < 0 || uint32_t(index) >= count || count > (LEVEL_COUNT - LEVELS) / 4)
                return {};
            uint32_t level = LoadBE32(MANAGERS + LEVELS + 4 * index);
            uint32_t name = level ? LoadBE32(level + LEVEL_NAME) : 0;
            return name ? std::string(reinterpret_cast<const char*>(g_memory.Translate(name))) : std::string();
        }

        void StoreFloat(uint32_t guest, float value)
        {
            uint32_t bits;
            memcpy(&bits, &value, 4);
            StoreBE32(guest, bits);
        }

        // Our lights still in their slots (the game may have cleared its lights when the level reloaded).
        bool StillPlaced(uint32_t manager)
        {
            for (const Placed& p : g_placed)
                if (LoadBE32(manager + (p.slot + 6) * 4) != p.light)
                    return false;
            return true;
        }

        void Release(PPCContext& ctx, uint8_t* base, bool free)
        {
            if (free && g_manager && Manager(LIGHT_MANAGER) == g_manager)
                for (const Placed& p : g_placed)
                {
                    if (LoadBE32(g_manager + (p.slot + 6) * 4) != p.light)
                        continue;
                    PPCContext call = ctx;
                    call.r3.u64 = g_manager;
                    call.r4.u64 = p.slot;
                    sub_82221E78(call, base);
                }
            if (!g_placed.empty())
                Log("[cott] custom level lights: %zu %s", g_placed.size(), free ? "removed" : "gone with the level");
            g_placed.clear();
            g_manager = 0;
            g_level = -1;
        }

        void Place(PPCContext& ctx, uint8_t* base, uint32_t manager, int32_t index, const std::string& level)
        {
            for (const Light& l : g_lights)
            {
                if (plat::CompareNoCase(l.level.c_str(), level.c_str()) != 0)
                    continue;
                PPCContext call = ctx;
                call.r3.u64 = manager;
                sub_82221FE0(call, base);
                uint32_t slot = call.r3.u32;
                if (slot >= SLOTS)
                {
                    Log("[cott] custom level lights: the game's light manager is full");
                    break;
                }
                uint32_t light = LoadBE32(manager + (slot + 6) * 4);
                if (!light)
                    continue;
                // brightness 1 / (a0 + a2 d^2): strength at the centre, about 5% of it at the range
                float s = std::max(l.strength, 0.01f), range = std::max(l.range, 0.1f);
                StoreFloat(light + L_A0, 1.0f / s);
                StoreFloat(light + L_A1, 0.0f);
                StoreFloat(light + L_RANGE, range);
                call = ctx;
                call.r3.u64 = light;
                call.f1.f64 = 1.0 / s;
                call.f2.f64 = 0.0;
                call.f3.f64 = 19.0 / (s * range * range);
                sub_822F6A80(call, base);
                auto byte = [](float c) { return uint32_t(std::lround(std::clamp(c, 0.0f, 1.0f) * 255.0f)); };
                call = ctx;
                call.r3.u64 = light;
                call.r4.u64 = 0xFF000000u | (byte(l.r) << 16) | (byte(l.g) << 8) | byte(l.b);
                sub_822F60B8(call, base);
                uint32_t pos = GuestAlloc(16);
                StoreFloat(pos, l.x);
                StoreFloat(pos + 4, l.y);
                StoreFloat(pos + 8, l.z);
                StoreFloat(pos + 12, 1.0f);
                call = ctx;
                call.r3.u64 = light;
                call.r4.u64 = pos;
                uint32_t setPosition = LoadBE32(LoadBE32(light) + 32);
                (PPC_LOOKUP_FUNC(base, setPosition))(call, base);
                call = ctx;
                call.r3.u64 = light;
                call.r4.u64 = 1;
                sub_822F6108(call, base);
                g_placed.push_back({ slot, light, pos });
            }
            g_manager = manager;
            g_level = index;
            if (!g_placed.empty())
                Log("[cott] custom level lights: %zu placed in %s", g_placed.size(), level.c_str());
        }
    }

    bool Active() { return !g_placed.empty(); }

    void RunPending(PPCContext& ctx, uint8_t* base)
    {
        Load();
        if (g_lights.empty())
            return;
        uint32_t manager = Manager(LIGHT_MANAGER);
        int32_t index = int32_t(LoadBE32(MANAGERS + LEVEL_INDEX));
        if (g_manager && (manager != g_manager || index != g_level || !StillPlaced(manager)))
            Release(ctx, base, manager == g_manager && StillPlaced(manager));
        if (!g_playing && g_manager)
            Release(ctx, base, StillPlaced(manager) && manager == g_manager);
        if (!g_playing || !manager || g_manager)
            return;
        std::string level = LevelName(index);
        if (level.empty())
            return;
        Place(ctx, base, manager, index, level);
    }

    void NoteFrontendNode(uint32_t node)
    {
        if (node == NODE_IN_GAME)
            g_playing = true;
        else if (node == NODE_HUB || node == NODE_LOADING_HUB || node == NODE_MAIN_MENU)
            g_playing = false;
    }
}

