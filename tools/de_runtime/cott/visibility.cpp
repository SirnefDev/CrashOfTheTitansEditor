// Crash invisible after a jack that began or went on out of the camera's view (docs/RESEARCH.md 69).
//
// The game's per-view loop (sub_82256EC0) asks every render object for its box (sub_82227768) and tests it against the
// camera. In view: the object's animation goes on and it is drawn. Out of view: neither. The box comes from the pose, so
// a Crash who leaves the picture in the middle of his jump keeps that pose, and with it the place the game looks for him
// at, until the camera happens to turn there; seated on his titan in plain view he stayed invisible.
//
// A render object is only tested while its flag 2 (+0x12) is set, read right after the box; without it the object always
// counts as in view. The game's fight events use that too. The players' Crashes get it taken off here, every time, because
// those events may set it again. Hidden objects stay hidden: that is another flag (1).
#include "../kernel/kernel.h"
#include "../kernel/memory.h"

extern "C" PPC_FUNC(__imp__sub_82227768);  // CRenderObject3D: its box in the world

namespace
{
    constexpr uint32_t PLAYERS = 0x824A76A4 + 16;                // CGameDatabase: the two players' Crashes
    constexpr uint32_t ACTOR_TRANSFORM = 0x2C, OBJECT_TRANSFORM = 0x30, OBJECT_FLAGS = 0x10, TEST_VIEW = 2;
}

PPC_FUNC(sub_82227768)
{
    uint32_t object = ctx.r3.u32, transform = LoadBE32(object + OBJECT_TRANSFORM);
    if (transform)
        for (uint32_t player = 0; player < 2; player++)
        {
            uint32_t actor = LoadBE32(PLAYERS + 4 * player);
            if (actor && LoadBE32(actor + ACTOR_TRANSFORM) == transform)
                StoreBE32(object + OBJECT_FLAGS, LoadBE32(object + OBJECT_FLAGS) & ~TEST_VIEW);
        }
    __imp__sub_82227768(ctx, base);
}
