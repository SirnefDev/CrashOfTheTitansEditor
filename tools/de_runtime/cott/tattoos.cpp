// Crash of the Titans editor: custom titans' tattoos (tools/cotlib/tattoo.py, docs/RESEARCH.md §51).
//
// While Crash controls a titan the game blends its skin palette towards the jacked one, every frame: up to 0.5 in a
// quarter second, then swinging between 0.5 and 1.0 (sub_822212C0) - the tattoos glow in and out. The blend itself is
// sub_8221EC48(drawable, f1 = blend, r4 = result, r5 = jacked palette, r6 = base palette), 256 words A R G B.
// A custom titan's jacked texture may also change parts that must not glow (black in its glow mask): their slots carry
// alpha 254 in the jacked palette (the game's own palettes are all 255), and are blended to the full jacked colour.
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include <algorithm>

extern "C" PPC_FUNC(__imp__sub_8221EC48);

PPC_FUNC(sub_8221EC48)
{
    constexpr uint8_t STEADY = 254;
    uint32_t result = ctx.r4.u32, jacked = ctx.r5.u32, normal = ctx.r6.u32;
    float blend = float(ctx.f1.f64);
    __imp__sub_8221EC48(ctx, base);
    const uint8_t* to = g_memory.Translate(jacked);
    const uint8_t* from = g_memory.Translate(normal);
    uint8_t* out = g_memory.Translate(result);
    // The game's blend stays at 0.5 or more while jacked: twice that is the full jacked colour all along.
    int b = int(std::clamp(blend * 2.0f, 0.0f, 1.0f) * 255.0f);
    for (int i = 0; i < 256 * 4; i += 4)
        if (to[i] == STEADY)
            for (int c = 1; c < 4; ++c)
                out[i + c] = uint8_t((from[i + c] * (255 - b) + to[i + c] * b) / 255);
}
