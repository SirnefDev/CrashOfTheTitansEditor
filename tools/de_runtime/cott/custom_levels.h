#pragma once

// Crash of the Titans editor: the custom levels' chapter select (custom_levels.cpp).
//
// X on the episode screen (HUB, frontend node 575) opens a copy of it that lists the custom levels of the enabled
// mods instead of the episodes: the game's own screen, code and dolls, with the custom levels' data. LB / RB go
// through the custom levels only; X or B goes back to the episodes. Each custom level shows its "line above it"
// (text key Episode_<level>), its picture (EpisodeArt frame 21, 22, ...) and two voodoo dolls: CRASH'S STATS and
// REPLAY CHAPTER, the cone doll in the tier reached (a purple doll with green eyes until the level is completed,
// then wood, bronze, silver, gold).
//
// How: the HUB's episode index goes to 20 + k for custom level k (the game's data has 20 episodes, 0-19), and hooks
// keep the screen there: next / previous inside the custom levels, the doll block, the doll's tier, REPLAY CHAPTER.
// The editor / mod launcher puts the rest in the game's own data (tools/cotlib/hubmenu.py): timeline items 21+ and
// one doll block per level in Frontend.bfig, the pictures in the frontend page, the purple doll's texture; and
// <mod>\cott\custom_levels.txt, one line per level: level, doll block record, minions, spybots, combo targets. The
// tiers reached are kept in <userdata>\cott_custom_levels.txt: the game's save has room for 20 episodes only.

#include "../kernel/xinput_types.h"

#include <cstdint>

struct PPCContext;

namespace cott::custom_levels
{
    // The frontend screen shown (frontend_hooks.cpp, game thread): records the tier at a custom level's results.
    void NoteFrontendNode(uint32_t node);
    // The frontend's exit from `node` (frontend_hooks.cpp, game thread): X / B switching, REPLAY CHAPTER.
    int32_t OverrideExit(PPCContext& ctx, uint8_t* base, uint32_t tree, uint32_t node, int32_t exit);
    // Controller 0 as the game is about to see it (xam_input_imports.cpp): X on the episode screen opens / closes
    // the custom levels' copy of it, B closes it, Y plays another custom level (the game sees none of them there).
    void FilterGameInput(XINPUT_GAMEPAD& pad, bool poll);
    // Game thread, every script update (dev_tools.cpp): the switch's sound.
    void RunPending(PPCContext& ctx, uint8_t* base);
}
