#pragma once
#include <cstdint>

namespace cott::species
{
    uint32_t Input(uint32_t actor, uint32_t event);
    void Mix(float* left, float* right, uint32_t count, float gain);
    // Lock-on special (docs/RESEARCH.md §50): the lock phase's state for Lua (GetTransformRow(79).x):
    // 0 none, 1 locking, 2 the special fires at the locks.
    int LockState();
    // The forced roll's node is only starting again (GetTransformRow(79).y = 1): the titan keeps rolling.
    bool RollGoesOn();
    // A titan with this fight tree just spawned: what is remembered about an earlier one at its address is void.
    void Spawned(uint32_t tree);
    void CancelLock();   // the lock phase ends without firing (the special isn't charged)
}
