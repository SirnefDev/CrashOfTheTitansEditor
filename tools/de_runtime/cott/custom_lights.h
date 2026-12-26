#pragma once

// Crash of the Titans editor: the light sources of custom levels light the characters near them
// (custom_lights.cpp). The level itself gets them baked by the editor; this adds them to the game's light manager
// while the level is played. <mod>\cott\custom_lights.txt: level, x, y, z, r, g, b, strength, range per line.

#include <cstdint>

struct PPCContext;

namespace cott::custom_lights
{
    // Game thread, every script update (dev_tools.cpp): places / removes the lights.
    void RunPending(PPCContext& ctx, uint8_t* base);
    // The frontend screen shown (frontend_hooks.cpp): in a level (node 630) or not.
    void NoteFrontendNode(uint32_t node);
    // Lights of the level being played are in the light manager.
    bool Active();
}
