// Crash of the Titans editor: room for more locators in a level (docs/RESEARCH.md §67).
//
// The game's start-up code sub_824226D8 reserves 1024 bytes for its list of world locators: 256 of them. A level's
// next locator is made but silently left out of the list, and the first thing that looks for it by name crashes the
// game. L1_E1 has 252 of its own and every enemy an objective spawns needs one. Everything that uses the list walks it
// from its begin to its end pointer, so a longer block is all it takes. level.MAX_LOCATORS in cotlib is this number.
#include "../diagnostics.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"

extern "C" PPC_FUNC(__imp__sub_824226D8);
PPC_EXTERN_FUNC(sub_821FDB20);              // r3 = size -> a new block
PPC_EXTERN_FUNC(sub_821FDB30);              // r3 = a block to free

namespace
{
    constexpr uint32_t LIST = 0x824ABEB4;   // +0 begin, +4 end, +8 end of the block
    constexpr uint32_t STOCK = 256, ROOM = 1024;
}

PPC_FUNC(sub_824226D8)
{
    __imp__sub_824226D8(ctx, base);
    uint32_t old = LoadBE32(LIST);
    if (!old || LoadBE32(LIST + 4) != old || LoadBE32(LIST + 8) != old + 4 * STOCK)
        return;                             // not the list this was written for: left as it is
    PPCContext call = ctx;
    call.r1.u32 = ctx.r1.u32 - 256;
    call.r3.u32 = 4 * ROOM;
    sub_821FDB20(call, base);
    uint32_t block = call.r3.u32;
    if (!block)
        return;
    StoreBE32(LIST, block);
    StoreBE32(LIST + 4, block);
    StoreBE32(LIST + 8, block + 4 * ROOM);
    call.r3.u32 = old;
    sub_821FDB30(call, base);
    Log("[cott] room for %u locators per level", ROOM);
}
