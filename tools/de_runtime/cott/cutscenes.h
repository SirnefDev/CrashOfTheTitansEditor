#pragma once

// Crash of the Titans editor: custom cutscenes' camera (cutscenes.cpp, tools/cotlib/cutscenes.py).

#include <cstdint>

struct PPCContext;

namespace cott::gameplay
{
    bool Camera(uint32_t view, float x, float y, float z);
}

namespace cott::cutscenes
{
    // The game's script update (game thread): watch the cutscenes' named flags.
    void RunPending(PPCContext& ctx, uint8_t* base);
    // After the game's camera update (CCameraBehaviourController::vf08, phase 3): drive the view camera
    // while a cutscene plays. dt in seconds.
    void Camera(PPCContext& ctx, uint8_t* base, float dt);
    // Frontend node changes: playing a level or not.
    void NoteFrontendNode(uint32_t node);
    bool Active();
    // A fight tree asks whether `actor` pressed input `event`: a steered attack's press (true) or not.
    // After a forced special press: the next charge check should pass (once).
    bool ChargeNext();
    // The shot target of `actor`'s steered ranged attack, if it is shooting one (xyz into out).
    bool Aim(uint32_t actor, float out[3]);
    bool ForceInput(PPCContext& ctx, uint8_t* base, uint32_t actor, uint32_t type, uint32_t event);
    // Play a game sound (sound group, entry) through the frontend, as Lua's PlaySound (lock-on's reticule_lock).
    void PlayGameSound(PPCContext& ctx, uint8_t* base, const char* group, const char* entry, float volume);
    void ProbeHit(uint32_t actor, uint32_t type, uint32_t event);
}
