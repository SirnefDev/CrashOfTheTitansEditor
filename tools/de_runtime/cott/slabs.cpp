// Crash of the Titans editor: the game's small-block memory (docs/RESEARCH.md §56).
//
// sub_821FDD90 makes three slabs of 4 KB pages from the table at 0x824648C8 ("Small / Medium / Large Slab"); every
// animation, skeleton and other small block of a level lives there. A block that finds no pages is null, and the
// loader writes through it: the game crashes while loading the level. The HD remaster alone nearly fills them, so a
// custom titan (its clips above all) or a few more kinds of enemies no longer fit. The main heap they are cut from has
// over 90 MB to spare in a level, so they get twice their pages here (17 MB more). COTT_SLABS=1 logs how full they
// are, COTT_SLABS=stock too, with the game's own sizes.
#include "../diagnostics.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include <cstdlib>
#include <cstring>

extern "C" PPC_FUNC(__imp__sub_821FDD90);
extern "C" PPC_FUNC(__imp__sub_821FF690);
extern "C" PPC_FUNC(__imp__sub_82200408);

namespace
{
    constexpr uint32_t SLABS = 0x824A7BB4;      // the three slabs
    constexpr const char* NAMES[3] = { "small", "medium", "large" };
    constexpr uint32_t TABLE = 0x824648C8;      // per slab, 32 bytes: ..., +12 number of pages, +16 pages per block
    constexpr uint32_t PAGES[3] = { 0x85E, 0x50A, 0x35C };
    const char* const g_option = std::getenv("COTT_SLABS");
    const bool g_report = g_option != nullptr;

    void Report(const char* why)
    {
        for (int i = 0; i < 3; ++i)
            if (uint32_t slab = LoadBE32(SLABS + 4 * i))
                Log("[slabs] %s: %s slab %u of %u KB used, most %u KB, %u blocks, pages of %u bytes, %u per block", why, NAMES[i],
                    (LoadBE32(slab + 20) - LoadBE32(slab + 24)) / 1024, LoadBE32(slab + 20) / 1024, LoadBE32(slab + 28) / 1024,
                    LoadBE32(slab + 32), LoadBE32(slab + 40), LoadBE32(slab + 44));
    }

    void ReportHeap(PPCContext& ctx, uint8_t* base, const char* why)
    {
        for (uint32_t id = 0; id < 10; ++id)
        {
            uint32_t heap = LoadBE32(0x824B2648 + 16 * id);
            if (!heap)
                continue;
            PPCContext call = ctx;
            call.r1.u32 = ctx.r1.u32 - 512;
            uint32_t out = call.r1.u32 + 200;
            call.r3.u32 = heap;
            call.r4.u32 = out;
            call.r5.u32 = out + 4;
            call.r6.u32 = out + 8;
            call.r7.u32 = out + 12;
            uint32_t target = LoadBE32(LoadBE32(heap) + 48);
            (PPC_LOOKUP_FUNC(base, target))(call, base);
            Log("[slabs] %s: heap %u: %u / %u / %u / %u KB", why, id, LoadBE32(out) / 1024, LoadBE32(out + 4) / 1024,
                LoadBE32(out + 8) / 1024, LoadBE32(out + 12) / 1024);
        }
    }
}

PPC_FUNC(sub_821FDD90)
{
    if (!g_option || std::strcmp(g_option, "stock"))
        for (uint32_t i = 0; i < 3; ++i)
            if (LoadBE32(TABLE + 32 * i + 12) == PAGES[i])
                StoreBE32(TABLE + 32 * i + 12, 2 * PAGES[i]);
    __imp__sub_821FDD90(ctx, base);
    if (g_report)
        Report("made");
}

PPC_FUNC(sub_82200408)
{
    __imp__sub_82200408(ctx, base);
    static uint32_t seen = 0;
    if (!g_report)
        return;
    uint32_t used = 0;
    for (int i = 0; i < 3; ++i)
        if (uint32_t slab = LoadBE32(SLABS + 4 * i))
            used += LoadBE32(slab + 28);
    if (used > seen + 1024 * 1024)
    {
        seen = used;
        Report("filling");
        ReportHeap(ctx, base, "filling");
    }
}

PPC_FUNC(sub_821FF690)
{
    uint32_t size = ctx.r5.u32;
    __imp__sub_821FF690(ctx, base);
    if (!ctx.r3.u32)
    {
        Log("[slabs] no room for a block of %u bytes", size);
        Report("full");
        ReportHeap(ctx, base, "full");
    }
}
