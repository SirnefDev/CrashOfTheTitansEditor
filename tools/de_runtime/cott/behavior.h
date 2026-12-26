#pragma once
#include <cstdint>

struct PPCContext;

// Behavior graphs of fully custom titans (behavior.cpp, tools/cotlib/behavior.py, docs/RESEARCH.md §57).
namespace cott::behavior
{
// After the AI manager updated its NPCs (once a frame): step the graphs.
void Update(PPCContext& ctx, uint8_t* base, uint32_t manager, float dt);
// The titan's fight tree looks for a way out of `node` (Strong's own indices) and the game found `found` (<= 0: none):
// the exit to take instead when the graph wants an attack or a guard. `goOn`: the combo step may go on to the next.
int32_t Exit(uint32_t part, uint32_t node, uint32_t prev, int32_t found, bool goOn);
// The fight tree enters `node`: the node to enter instead (the AI's light attack is always a single one).
uint32_t Enter(uint32_t part, uint32_t node);
// The combo step (0 = the first) whose light attack the graph plays: species.py's STEP copies.
uint32_t ComboStep(uint32_t part);
}
