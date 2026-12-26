#pragma once
#include <cstdint>

// Crash of the Titans editor: custom titans' projectile motion (projectiles.cpp, tools/cotlib/customtitan.py).

namespace cott::projectiles
{
// Lock-on (docs/RESEARCH.md §50): the launcher Lua last registered (code 10), its locked-target list
// (targeting object at launcher +216: +4 begin, +8 end, 24-byte entries {type, x y z, actor, 0}).
uint32_t LockCount();
void RequestLock();          // what SelectCurrentTarget does: the request bit 0x20 at +32
void ClearLocks();           // empty the list (end = begin)
void SnapshotLocks();        // the special fires: remember the locked enemies for its trail / radius pieces
void ForgetLocks();          // the special is over (or a new lock phase begins)
void PruneLocks();           // drop entries with no actor (the reticle on bare ground): only enemies are locks
}
