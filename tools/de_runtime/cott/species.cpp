// Fight tree subtype extensions for the editor runtime. Only mods with cott/species.txt opt in.
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include "species.h"
#include "projectiles.h"
#include "cutscenes.h"
#include "behavior.h"
#include <array>
#include <bit>
#include <cmath>
#include <atomic>
#include <vector>
#include <cstring>
#include <cstdlib>
#include <fstream>
#include <map>
#include <string>
#include <chrono>
#include <sstream>
#include <set>
#include <mutex>
#include <random>

extern "C" PPC_FUNC(__imp__sub_821199C0);
extern "C" PPC_FUNC(__imp__sub_82199E50);
extern "C" PPC_FUNC(__imp__sub_82191590);
extern "C" PPC_FUNC(__imp__sub_8211FE88);
extern "C" PPC_FUNC(__imp__sub_820BEED8);
extern "C" PPC_FUNC(__imp__sub_821A96C8);   // CheckInputEvent(part, input map type, event)
extern "C" PPC_FUNC(__imp__sub_82120EF8);   // draws the stamina rows (stars) over the titans
extern "C" PPC_FUNC(__imp__sub_820A71C8);   // one vertex into a stream (stream, position, colour, texture place)
extern "C" PPC_FUNC(__imp__sub_8210FA18);   // CDamageableBehaviour:SetBlockThreshold(this, f1)
extern "C" PPC_FUNC(__imp__sub_82141E58);   // CPhysicsBehaviour:CollidedWithSlideyFloor
extern "C" PPC_FUNC(__imp__sub_82141F08);   // CPhysicsBehaviour:CollidedWithAnySurface

namespace
{
    using Clip = std::vector<int16_t>;
    std::atomic<const Clip*> nextClip{nullptr};
    std::atomic<const Clip*> nextEffect{nullptr};
    struct Species
    {
        std::string name, base;
        std::string combo;
        bool infinite = false;
        bool walkingBeam = false;
        int specialMs = 4067, beamStartMs = 0;
        int slowMo = 0;     // jack presentation: 0 like the game (slow-mo the first time, then sometimes), 1 never
        std::vector<unsigned> waits;
        std::vector<unsigned> stepMs;   // each combo step's timeline length
        std::vector<std::array<float, 2>> light{{60.f, 30.f}};  // AI light attacks, each combo step's: frame it may end /
                                                                // the combo may go on
        unsigned guardMs = 0;           // the guard attack's timeline length (0 = no guard attack)
        float rollSeconds = 0;          // forced roll: the node starts again after this long (0 = never)
        unsigned lockMax = 0;           // lock-on special: locks allowed (0 = no lock-on)
        float starSize = 1, starLift = 0;   // the row of stamina stars: times the game's size, units up
        bool lockFirst = false;         // the tap that starts the lock phase locks too (its cursor was up already)
        std::array<char, 5*256> text{};
        mutable uint32_t buffer = 0;
        std::map<uint32_t, Clip> voices, sounds;
        std::map<uint32_t, uint32_t> branches;
    };

    // Guard attack (species.py GUARD): private copies of exit 611 -> node 612 (HeavyAttackNormal) -> 613/614 + exits
    // 615..618, under JackedBlock. Blocking nodes: JackedBlock 317 (StrongSpike 372), JackedBlockIdle 379 (384),
    // JackedAttackBlocked 390. West (light, event 8) while blocking takes the copied exit.
    constexpr uint32_t GUARD = 22000, GUARD_FIRST = 611, GUARD_LAST = 618;
    constexpr uint32_t INPUT_GROUND = 6, EVENT_LIGHT = 8;
    // Guard walk (species.py GUARD_WALK): private copies of Battler's exit 323 -> node 324 (JackedBattlerBlock:
    // walk/idle blend 325, rider 326, exits 327..330). Where the block would settle into JackedBlockIdle (exit
    // 377 from JackedBlock, 406 from JackedAttackBlocked, both -> 379), the titan takes the copied exit instead.
    constexpr uint32_t WALK = 23000, WALK_FIRST = 323, WALK_LAST = 330, WALK_NODE = 324;
    // Forced roll (species.py ROLL): private copies of exit 611 -> node 612 again, under JackedGround 301 (blend
    // 310). The titan takes the copied exit when the floor slides (Roller's ExitSlidyFloor) and its 618 once it
    // has stood off it for a moment.
    // Behavior graphs (species.py STEP, GUARD_LEAVE): private copies of Ground's exit 29 -> light attack 30 / 75 / 76 for
    // the combo steps after the first, and a way out of the AI's guard (Block 118) back to Ground.
    constexpr uint32_t STEP = 25000, STEP_SPAN = 100, STEP_FIRST = 29, STEP_LAST = 83, STEP_END = 30000;
    constexpr uint32_t ROLL = 24000, JACKED_GROUND = 301, JACKED_LOCO = 310;
    constexpr uint32_t CONSTANT = 1085;             // HLConstantEffects; its block is the next record (cotlib/passive.py)
    constexpr int64_t ROLL_MIN_MS = 500, ROLL_OFF_MS = 250;
    bool Blocking(uint32_t node, uint32_t prev)
    {
        for (uint32_t n : {node, prev})
            if (n == 317 || n == 372 || n == 379 || n == 384 || n == 390 || n == WALK_NODE || n == WALK_NODE + 1)
                return true;
        return false;
    }

    uint64_t NameId(const std::string& text)
    {
        // sub_822845A0, seed zero. Species identifiers are ASCII.
        uint64_t id = 0;
        for (unsigned char c : text)
            id = (id * 65599) ^ c;
        return id;
    }

    struct Registry
    {
        std::map<uint64_t, Species> types;
        std::map<uint32_t, uint32_t> original, shifted;
    };

    const Registry& Data()
    {
        static const auto types = [] {
            Registry result;
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream file(mod.root / "cott" / "species.txt");
                std::string name, parent;
                uint32_t src, dst;
                while (file >> name >> parent >> src >> dst)
                {
                    result.original[dst] = src >= 30000 ? 509 + (src-30000)%2 : src == 20000 ? 816 :
                        src >= 21000 && src <= 21002 ? 669 + src - 21000 :
                        src >= GUARD && src <= GUARD + GUARD_LAST - GUARD_FIRST ? GUARD_FIRST + src - GUARD :
                        src >= WALK && src <= WALK + WALK_LAST - WALK_FIRST ? WALK_FIRST + src - WALK :
                        src >= STEP && src < STEP_END ? STEP_FIRST + (src - STEP) % STEP_SPAN :
                        src >= ROLL && src <= ROLL + GUARD_LAST - GUARD_FIRST ? GUARD_FIRST + src - ROLL : src;
                    if (name == "-")
                    {
                        result.shifted[src] = dst;
                        continue;
                    }
                    auto& type = result.types[NameId(name)];
                    type.name = name;
                    type.base = parent;
                    type.branches[src] = dst;
                }
                std::ifstream combos(mod.root / "cott" / "combos.txt");
                std::string buttons,line;
                while (std::getline(combos,line))
                {
                    std::istringstream row(line);
                    if (!(row >> name >> buttons)) continue;
                    auto it = result.types.find(NameId(name));
                    if (it == result.types.end() || name.size() != 15 || name.substr(0,5) != "Cott_" ||
                        name.find_first_not_of("0123456789abcdef",5) != std::string::npos ||
                        buttons.find_first_not_of("WN") != std::string::npos)
                        continue;
                    auto& type = it->second;
                    type.combo = buttons;
                    type.waits.assign(buttons.size(),0);
                    if (row >> type.infinite)
                        for (auto& ms : type.waits) row >> ms;
                    row >> type.walkingBeam >> type.specialMs >> type.beamStartMs;
                    if (!(row >> type.slowMo)) type.slowMo = 0;
                    type.stepMs.assign(buttons.size(),0);
                    bool steps = true;
                    for (auto& ms : type.stepMs)
                        if (!(row >> ms)) { ms = 0; steps = false; break; }
                    if (!steps || !(row >> type.guardMs)) type.guardMs = 0;
                    std::ifstream strings(mod.root / "cott" / (name + ".tut"), std::ios::binary);
                    if (!strings.read(type.text.data(), type.text.size()))
                        type.text.fill(0);
                    for (int i=254; i<1280; i+=256)
                        type.text[i] = type.text[i+1] = 0;
                    std::vector<uint32_t> nodes{75,76,78,79,137,506,80,509,517,104,112,610,187,669,257,265,267,865,870,875,840,845,850,780,811,946,763,125,372,896};
                    for (uint32_t i=3;i<buttons.size();++i) nodes.push_back(30000+2*i);
                    for (bool sound : {false,true})
                    for (auto node : nodes)
                    {
                        auto path = mod.root / "cott" / (name+"_"+std::to_string(node)+(sound?".sfx":".pcm"));
                        std::ifstream pcm(path,std::ios::binary | std::ios::ate);
                        if (!pcm)
                            continue;
                        auto bytes = std::streamoff(pcm.tellg());
                        if (bytes<=0 || bytes%2 || bytes>48000*2*30)
                            continue;
                        Clip samples(bytes/2);
                        pcm.seekg(0);
                        if (pcm.read(reinterpret_cast<char*>(samples.data()),bytes))
                            (sound?type.sounds:type.voices).emplace(node,std::move(samples));
                    }
                }
            }
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream lockon(mod.root / "cott" / "lockon.txt");
                std::string name;
                unsigned count, first;
                while (lockon >> name >> count >> first)
                    if (auto it = result.types.find(NameId(name)); it != result.types.end())
                    {
                        it->second.lockMax = count;
                        it->second.lockFirst = first != 0;
                    }
            }
            for (const auto& mod : vfs::Mods())
            {
                std::ifstream light(mod.root / "cott" / "light.txt");
                for (std::string row; std::getline(light, row);)
                {
                    std::istringstream in(row);
                    std::string titan;
                    std::vector<std::array<float, 2>> steps;
                    in >> titan;
                    for (std::array<float, 2> v; in >> v[0] >> v[1];) steps.push_back(v);
                    if (auto it = result.types.find(NameId(titan)); it != result.types.end() && !steps.empty())
                        it->second.light = std::move(steps);
                }
                std::ifstream stars(mod.root / "cott" / "stars.txt");
                std::string starred;
                float size, lift;
                while (stars >> starred >> size >> lift)
                    if (auto it = result.types.find(NameId(starred)); it != result.types.end())
                    {
                        it->second.starSize = size;
                        it->second.starLift = lift;
                    }
                std::ifstream rolls(mod.root / "cott" / "roll.txt");
                std::string name;
                float seconds;
                while (rolls >> name >> seconds)
                    if (auto it = result.types.find(NameId(name)); it != result.types.end())
                        it->second.rollSeconds = seconds;
            }
            return result;
        }();
        return types;
    }

    thread_local uint32_t inputActor = 0;

    // Jack presentation of custom titans. The game shows the slow-motion "FirstTime" jack (257, roar) until a
    // species has been jacked, then sometimes "OtherTimes" (265, short slow motion) or the plain "Normal" jack
    // (267). It keys that on per-species data custom titans don't have, so they always got FirstTime. The runtime
    // keeps its own record per user data folder (cott_jacked.txt) and picks like the game does.
    constexpr uint32_t JACK_FIRST = 257, JACK_OTHER = 265, JACK_NORMAL = 267;
    std::mutex jackLock;
    std::set<std::string>& Jacked()
    {
        static std::set<std::string> names = [] {
            std::set<std::string> out;
            std::ifstream in(vfs::UserDataDir() / "cott_jacked.txt");
            std::string line;
            while (std::getline(in, line))
                if (!line.empty()) out.insert(line);
            return out;
        }();
        return names;
    }

    uint32_t JackPresentation(const std::string& name, int slowMo, uint32_t n)
    {
        std::lock_guard<std::mutex> lock(jackLock);
        auto& seen = Jacked();
        bool before = seen.count(name) > 0;
        if (!before)
        {
            seen.insert(name);
            std::ofstream(vfs::UserDataDir() / "cott_jacked.txt", std::ios::app) << name << "\n";
        }
        if (slowMo == 1)
            return JACK_NORMAL;
        if (!before)
            return JACK_FIRST;
        if (n != JACK_FIRST)
            return n;
        static std::mt19937 rng{std::random_device{}()};
        return rng() % 3 == 0 ? JACK_OTHER : JACK_NORMAL;
    }

    thread_local char nextButton = 0;
    struct Chain
    {
        uint32_t step = 0, pending = 0;
        bool enteringBeam = false, inBeam = false;
        std::chrono::steady_clock::time_point started{};
        std::chrono::steady_clock::time_point beamEnd{};
    };
    thread_local std::map<uint32_t,Chain> chains;
    // Actors on their private guard attack copy, and when it started.
    thread_local std::map<uint32_t, std::chrono::steady_clock::time_point> guarding;
    thread_local std::set<uint32_t> walking;      // actors on their private guard walk copy

    // Actors on their private forced roll copy: when it started, when the floor last slid.
    struct Rolling { int64_t started = 0, slid = 0; };
    thread_local std::map<uint32_t, Rolling> rolling;
    std::atomic<bool> rollGoesOn{false};

    // Lock-on special. The jacked special exits (to JackedAttackSpecial 639) of a lock-on titan first lead to the
    // lock phase: its own JackedBlockIdle (379, entered through 377) with the game's exits held back but getting hit /
    // unjacking; each special tap locks the target under the reticle, releasing block or filling the locks takes
    // the special exit (ExitSpecial 638 -> 639).
    constexpr uint32_t LOCK_NODE = 379, LOCK_ENTER = 377, LOCK_HIT = 386, LOCK_UNJACK = 387, LOCK_BLOCKED = 388,
                       LOCK_RELEASE = 389, LOCK_FIRE = 638, EVENT_SPECIAL = 9;
    std::atomic<int> lockState{0};
    std::atomic<bool> lockCancel{false};   // Lua: the special isn't charged (launcher command 12)
    int64_t NowMs()
    {
        return std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    struct LockPhase
    {
        uint32_t exit = 0;       // the special exit to take when it fires (ExitSpecial -> JackedAttackSpecial)
        bool inside = false;     // reached JackedBlockIdle
        bool pressed = true;     // special still down (the press that began the phase counts as down)
        bool settled = false;    // targeting has had time to come on
        uint32_t locks = 0;      // enemies locked so far (the sound plays for each new one)
        int64_t started = 0;
    };
    thread_local std::map<uint32_t, LockPhase> lockPhases;
    thread_local std::set<uint32_t> lockRefused;   // cancelled (no charge): wait for special to be let go
    const Species* tutorial[2]{};

    // Test only. The Strong controller holds CDamageableBehaviour and
    // CJackingBehaviour. Current and maximum values are pointers to floats.
    void ProbeVitals(uint32_t actor)
    {
        const auto damage = LoadBE32(actor+220);
        const auto jack = LoadBE32(actor+328);
        if (!damage || !jack) return;
        auto number = [](uint32_t addr) {
            uint32_t bits = LoadBE32(addr);
            float value;
            memcpy(&value,&bits,sizeof(value));
            return value;
        };
        auto field = [&](uint32_t obj, uint32_t offset) {
            const auto addr = LoadBE32(obj+offset);
            return addr ? number(addr) : -1.f;
        };
        const std::array<float,6> values{field(damage,64),field(damage,68),
            field(jack,40),field(jack,44),number(damage+132),number(damage+136)};
        static thread_local std::map<uint32_t,std::array<float,6>> previous;
        if (previous[actor]==values) return;
        previous[actor] = values;
        Log("[species] VITALS hp %.2f/%.2f stamina %.2f/%.2f deflect %.1f block %.1f",
            values[0],values[1],values[2],values[3],values[4],values[5]);
    }

    void ProbeSpikeCount(const char* when)
    {
        uint32_t stats = LoadBE32(0x824A7A24 + 23*4);
        if (stats)
            Log("[species] Spike counter %s %u",when,LoadBE32(stats+(93+30+114)*4));
    }

    const Species* Lookup(uint32_t tree)
    {
        const auto& types = Data().types;
        if (types.empty() || !tree)
            return nullptr;
        const uint64_t id = (uint64_t(LoadBE32(tree + 32)) << 32) | LoadBE32(tree + 36);
        auto it = types.find(id);
        return it == types.end() ? nullptr : &it->second;
    }
}

static void MixChannel(float* left,float* right,uint32_t count,float gain,
                       std::atomic<const Clip*>& pending,const Clip*& current,size_t& cursor)
{
    if (auto* clip = pending.exchange(nullptr))
    {
        current = clip;
        cursor = 0;
    }
    if (!current)
        return;
    for (uint32_t i=0;i<count && cursor<current->size();i++)
    {
        float sample = (*current)[cursor++] * (gain * 0.65f / 32768);
        left[i] += sample;
        right[i] += sample;
    }
    if (cursor==current->size())
        current = nullptr;
}

void cott::species::Mix(float* left,float* right,uint32_t count,float gain)
{
    static const Clip *voice = nullptr, *sound = nullptr;
    static size_t v = 0, s = 0;
    MixChannel(left,right,count,gain,nextClip,voice,v);
    MixChannel(left,right,count,gain,nextEffect,sound,s);
}

// Test only (COTT_MEM_DIR): once a second, a custom titan's controller object and the
// objects it points to in the physical view, to find which fields AI orders change.
static void ProbeMemory(uint32_t actor)
{
    static const char* dir = std::getenv("COTT_MEM_DIR");
    if (!dir || !actor || !Lookup(LoadBE32(actor + 232)))
        return;
    static std::map<uint32_t,std::chrono::steady_clock::time_point> last;
    auto now = std::chrono::steady_clock::now();
    auto& t = last[actor];
    if (now - t < std::chrono::seconds(1))
        return;
    t = now;
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count();
    std::ofstream out(std::string(dir) + "/" + std::to_string(actor) + "_" + std::to_string(ms) + ".txt");
    auto physical = [](uint32_t a) { return a >= 0xA0000000u && a < 0xBFFFF000u; };
    for (uint32_t off = 0; off < 0x800; off += 4)
    {
        uint32_t v = LoadBE32(actor + off);
        out << "A " << off << " " << v << "\n";
        if (physical(v) && (v & 3) == 0)
        {
            out << "P " << off;
            for (uint32_t k = 0; k < 0x400; k += 4)
                out << " " << LoadBE32(v + k);
            out << "\n";
        }
    }
}

// Test only (COTT_STR_FILE): log the text at guest addresses listed in a file (hex, one per line).
// Test only (COTT_FIND_STR=a,b,...): log where those NUL-terminated strings are in the game image.
static void FindStrings()
{
    static bool done = false;
    static const char* list = std::getenv("COTT_FIND_STR");
    if (done || !list)
        return;
    done = true;
    std::stringstream ss(list);
    std::string word;
    while (std::getline(ss, word, ','))
    {
        const uint8_t* base = g_memory.Translate(0x82000000u);
        for (uint32_t i = 0; i + word.size() + 1 < 0x00600000u; i++)
            if (base[i] == uint8_t(word[0]) && !std::memcmp(base + i, word.c_str(), word.size() + 1)
                && (i == 0 || base[i - 1] == 0))
                Log("[cott] found %s at %08X", word.c_str(), 0x82000000u + i);
    }
}

static void ProbeStrings()
{
    FindStrings();
    static bool done = false;
    static const char* file = std::getenv("COTT_STR_FILE");
    if (done || !file)
        return;
    done = true;
    std::ifstream in(file);
    std::string line;
    while (std::getline(in, line))
    {
        uint32_t a = uint32_t(std::stoul(line, nullptr, 16));
        if (a < 0x82000000u || a >= 0x83000000u)
            continue;
        std::string text;
        for (uint32_t i = 0; i < 64; i++)
        {
            char c = char(*g_memory.Translate(a + i));
            if (c < 32 || c > 126) break;
            text += c;
        }
        Log("[cott] str %08X %s | %08X %08X %08X %08X %08X %08X %08X %08X", a, text.c_str(),
            LoadBE32(a), LoadBE32(a+4), LoadBE32(a+8), LoadBE32(a+12), LoadBE32(a+16), LoadBE32(a+20),
            LoadBE32(a+24), LoadBE32(a+28));
    }
}

uint32_t cott::species::Input(uint32_t actor, uint32_t event)
{
    ProbeStrings();
    ProbeMemory(actor);
    static const bool exitProbe = std::getenv("COTT_EXIT_PROBE") != nullptr;
    if (exitProbe && (event == 7 || event == 8))
        Log("[species] input actor %08X event %u inputActor %08X button %c", actor, event, inputActor, nextButton ? nextButton : '0');
    if (!inputActor || actor != inputActor || (event != 7 && event != 8))
        return event;
    if (nextButton == '-')
        return event == 8 ? 0 : event;
    if (nextButton == '.') return 0;
    // Light exits check event 8 (West), heavy exits 7 (North). A North step takes the light exit on North;
    // the heavy exit stays shut, or North would start Heavy and West would too (swapped).
    if (nextButton == 'N')
        return event == 8 ? 7 : 0;
    return event;
}

// The game records a tutorial number per player when a jack succeeds.
PPC_FUNC(sub_8211FE88)
{
    uint32_t obj = ctx.r3.u32, player = ctx.r4.u32;
    __imp__sub_8211FE88(ctx,base);
    if (player > 1 || Data().types.empty())
        return;
    auto* type = Lookup(obj+28);
    tutorial[player] = type;
    if (std::getenv("COTT_SPECIES_PROBE"))
        Log("[species] jack %08X %u id %08X%08X %s",obj,player,LoadBE32(obj+60),LoadBE32(obj+64),type ? type->name.c_str() : "-");
    if (type)
        StoreBE32(LoadBE32(0x824A7A24 + 13*4)+16600+4*player,40);
}

// Use the original FETutorialScreen, including its input icons and exit handling.
PPC_FUNC(sub_820BEED8)
{
    uint32_t screen = ctx.r3.u32, page = ctx.r4.u32;
    __imp__sub_820BEED8(ctx,base);
    if (Data().types.empty())
        return;
    uint32_t fm = LoadBE32(0x824A7A24 + 13*4);
    uint32_t player = LoadBE32(fm+16608);
    if (std::getenv("COTT_SPECIES_PROBE"))
    {
        Log("[species] tutorial %u player %u",page,player);
        ProbeSpikeCount("tutorial");
    }
    if (page != 40 || player > 1 || !tutorial[player] || (LoadBE32(fm+16652)&0x08000000))
        return;
    auto& type = *tutorial[player];
    if (!type.buffer)
    {
        type.buffer = GuestAlloc(type.text.size());
        if (!type.buffer)
            return;
        memcpy(g_memory.Translate(type.buffer),type.text.data(),type.text.size());
    }
    for (int i=0;i<5;i++)
    {
        uint32_t field = LoadBE32(screen+60+4*i);
        if (field)
            StoreBE32(field+156,type.buffer+256*i);
    }
}

// IsSubType: a new type retains its parent's movement and exit conditions.
PPC_FUNC(sub_821199C0)
{
    uint32_t tree = ctx.r3.u32, name = ctx.r4.u32;
    __imp__sub_821199C0(ctx, base);
    if (!ctx.r3.u32 && name)
        if (auto* type = Lookup(tree))
            if (type->base == reinterpret_cast<const char*>(g_memory.Translate(name)))
                ctx.r3.u64 = 1;
}

// The custom titans seen so far: the selectors' object (behavior.cpp's NPC) by its CActor (+156), which is what a
// behaviour's +28 points to.
static std::mutex titanLock;
static std::map<uint32_t, uint32_t> titans;
static std::set<uint32_t> newTrees;         // fight trees of titans that just spawned

void cott::species::Spawned(uint32_t tree)
{
    std::lock_guard<std::mutex> lock(titanLock);
    if (!Data().types.empty())
        newTrees.insert(tree);
}

struct Armor { bool on = false, stun = false; };
static std::mutex armorLock;
static std::map<uint32_t, Armor> armors;        // by the titan's CDamageableBehaviour

// The game uses the memory of dead titans (and of the last level's) again: a new one starts without their combo,
// guard, roll and lock-on.
static void Renew(uint32_t npc)
{
    {
        std::lock_guard<std::mutex> lock(titanLock);
        if (newTrees.empty() || !newTrees.erase(LoadBE32(npc + 232)))
            return;
    }
    chains.erase(npc);
    guarding.erase(npc);
    walking.erase(npc);
    rolling.erase(npc);
    lockPhases.erase(npc);
    lockRefused.erase(npc);
    std::lock_guard<std::mutex> lock(armorLock);
    armors.erase(LoadBE32(npc + 220));
}

static void Remember(uint32_t npc)
{
    std::lock_guard<std::mutex> lock(titanLock);
    titans[LoadBE32(npc + 156)] = npc;
}

static const Species* TypeOf(uint32_t actor)
{
    std::lock_guard<std::mutex> lock(titanLock);
    auto it = titans.find(actor);
    if (it == titans.end())
        return nullptr;
    if (LoadBE32(it->second + 156) == actor)
        if (auto* type = Lookup(LoadBE32(it->second + 232)))
            return type;
    titans.erase(it);        // that titan is gone, its memory is used again
    return nullptr;
}

// Anti-Interrupt keys (fighttree.py CottArmor): while one is on, a hit still takes health but the titan's fight tree doesn't
// see it, so nothing answers it. Lua: SetBlockThreshold(-1000001) begins, (-1000002) ends. RESEARCH section 70.
PPC_FUNC(sub_8210FA18)
{
    const double value = ctx.f1.f64;
    if (value > -999999.0)
    {
        __imp__sub_8210FA18(ctx, base);
        return;
    }
    const bool on = value > -1000001.5;
    std::lock_guard<std::mutex> lock(armorLock);
    armors[ctx.r3.u32].on = on;
    if (std::getenv("COTT_SPECIES_PROBE"))
        Log("[species] anti-interrupt %08X %s", ctx.r3.u32, on ? "on" : "off");
}

// The exits that answer a hit: 725 on its own (stun by a titan's skin, freeze, thrown, stunned, scared, goo, bounce, heavy to
// light), 956 with Crash riding. The game's instant deaths (732, 733, 968) and dying (1029) are not among them.
static bool AnswersHit(uint32_t exit)
{
    static const std::set<uint32_t> all{727, 728, 729, 730, 731, 742, 756, 769, 790, 797, 798, 804, 820, 830, 855,
                                        957, 966, 969, 970, 981, 982, 1005};
    return all.count(exit) != 0;
}

static void SelectArmored(PPCContext& ctx, uint8_t* base, bool exit)
{
    constexpr uint32_t DAMAGEABLE = 220, JACKING = 328, LAST_HIT = 244, STUN_STATE = 0x45C, STUNNED = 2, EXIT_STUN = 769;
    auto select = exit ? __imp__sub_82191590 : __imp__sub_82199E50;
    const uint32_t npc = ctx.r3.u32, damageable = LoadBE32(npc + DAMAGEABLE);
    Armor armor;
    {
        std::lock_guard<std::mutex> lock(armorLock);
        if (auto it = armors.find(damageable); it != armors.end())
            armor = it->second;
    }
    PPCContext again = ctx;
    select(ctx, base);
    const uint32_t n = ctx.r3.u32;
    if (!exit)
    {
        // Back to standing, or reacting after all: whatever its attack left on is over.
        if ((armor.on || armor.stun) && ((n >= 12 && n <= 17) || (n >= 301 && n <= 311) || (n >= 734 && n <= 1048)))
        {
            std::lock_guard<std::mutex> lock(armorLock);
            armors.erase(damageable);
        }
        return;
    }
    if (armor.on && ctx.r3.s32 > 0 && AnswersHit(n))
    {
        // As in a frame without a hit: the attack's own ways out (next combo step, done) still count.
        const uint32_t hit = LoadBE32(damageable + LAST_HIT);
        StoreBE32(damageable + LAST_HIT, 0);
        ctx = again;
        select(ctx, base);
        StoreBE32(damageable + LAST_HIT, hit);
        if (n == EXIT_STUN)
        {
            std::lock_guard<std::mutex> lock(armorLock);
            armors[damageable].stun = true;
        }
        if (std::getenv("COTT_SPECIES_PROBE"))
            Log("[species] anti-interrupt %08X held back %u", damageable, n);
    }
    else if (armor.stun && !armor.on)
    {
        // Its last star went while nothing could stop it: stunned now.
        const uint32_t jacking = LoadBE32(npc + JACKING);
        if (ctx.r3.s32 <= 0 && jacking && LoadBE32(jacking + STUN_STATE) == STUNNED)
            ctx.r3.u64 = EXIT_STUN;
        std::lock_guard<std::mutex> lock(armorLock);
        armors[damageable].stun = false;
    }
}

// The native selectors call themselves recursively in original index space.
// Translate only at the outer boundary, including the previous branch (r5).
static void SelectStrong(PPCContext& ctx, uint8_t* base, bool exit)
{
    static thread_local bool inside = false;
    static thread_local uint32_t recovering = 0;
    auto select = exit ? __imp__sub_82191590 : __imp__sub_82199E50;
    if (inside || Data().original.empty())
    {
        select(ctx, base);
        return;
    }
    uint32_t actor = ctx.r3.u32;
    auto index = [](const auto& map, uint32_t n) {
        auto it = map.find(n);
        return it == map.end() ? n : it->second;
    };
    ctx.r4.u64 = index(Data().original, ctx.r4.u32);
    ctx.r5.u64 = index(Data().original, ctx.r5.u32);
    auto* type = actor ? Lookup(LoadBE32(actor + 232)) : nullptr;
    if (type)
    {
        Remember(actor);
        Renew(actor);
    }
    static const bool readVitals = std::getenv("COTT_PUNCH_PROBE") != nullptr;
    if (readVitals && type) ProbeVitals(actor);
    Chain* chain = type && !type->combo.empty() ? &chains[actor] : nullptr;
    auto next = [&]() -> uint32_t {
        uint32_t step = chain->step+1;
        return type->infinite && step>=type->combo.size() ? 0 : step;
    };
    if (exit && type && !type->combo.empty())
    {
        uint32_t node = ctx.r4.u32, prev = ctx.r5.u32;
        bool attacking = node==508 || node==509 || prev==509 || node==506 || prev==506;
        uint32_t step = attacking ? next() : 0;
        if (node == 301 || prev == 310 || attacking)
            inputActor = actor;
        nextButton = step < type->combo.size() ? type->combo[step] : '-';
        if (attacking && chain->step<type->waits.size() &&
            std::chrono::steady_clock::now()-chain->started < std::chrono::milliseconds(type->waits[chain->step]))
            nextButton = '.';
    }
    uint32_t probeNode = ctx.r4.u32, probePrev = ctx.r5.u32;
    // The AI's light attack: these two leave after Spike's own frames 60 and 30, which are in the code. A shorter
    // swipe never got there and the titan froze: use the titan's own frames (customtitan.light_exits).
    const uint32_t graphStep = type ? cott::behavior::ComboStep(actor) : 0;
    bool goOn = false;
    if (exit && type && (probePrev == 76 || probePrev == 78))
    {
        const auto& light = type->light[std::min<size_t>(graphStep, type->light.size() - 1)];
        goOn = ctx.f1.f64 > light[1];
        ctx.f1.f64 = ctx.f1.f64 > light[probePrev == 76 ? 0 : 1] ? 1e6 : 0;
    }
    inside = true;
    if (type)
        SelectArmored(ctx, base, exit);
    else
        select(ctx, base);
    if (type)       // a behavior graph's attacks (behavior.cpp)
        ctx.r3.u64 = exit ? uint64_t(int64_t(cott::behavior::Exit(actor, probeNode, probePrev, ctx.r3.s32, goOn)))
                          : cott::behavior::Enter(actor, ctx.r3.u32);
    // HLConstantEffects, the effects a titan has all the time: the game's code only looks for Ratcicle there.
    if (!exit && type && probeNode == CONSTANT && ctx.r3.s32 <= 0 && type->branches.count(CONSTANT + 1))
        ctx.r3.u64 = CONSTANT + 1;
    bool lockPhase = false;
    if (exit && type && type->lockMax)
    {
        // Lock-on special, the game's own controls (Projectile.bfig: ExitAttackSpecial hangs off JackedBlock):
        // while blocking, special -> the lock phase; each special tap locks the target under the reticle;
        // releasing block (the game picks ExitStopBlocking) or filling the locks -> the special.
        auto special = [&]() {
            PPCContext call = ctx;
            call.r3.u64 = actor;
            call.r4.u64 = INPUT_GROUND;
            call.r5.u64 = EVENT_SPECIAL;
            __imp__sub_821A96C8(call, base);
            return (call.r3.u32 & 0xFF) != 0;
        };
        auto it = lockPhases.find(actor);
        bool startPress = it == lockPhases.end() && Blocking(probeNode, probePrev) &&
                          (ctx.r3.s32 <= 0 || ctx.r3.u32 == LOCK_ENTER) && special();
        if (it == lockPhases.end() && !startPress)
            lockRefused.erase(actor);                 // special let go: a cancelled press may try again
        if (startPress && !lockRefused.count(actor))
        {
            LockPhase phase;
            phase.exit = LOCK_FIRE;
            phase.started = NowMs();
            lockPhases[actor] = phase;
            cott::projectiles::ForgetLocks();
            lockState.store(1);
            ctx.r3.u64 = LOCK_ENTER;      // (re)enter JackedBlockIdle: its blocks turn aiming + targeting on
            lockPhase = true;
            if (std::getenv("COTT_SPECIES_PROBE"))
                Log("[species] %s actor %08X lock phase from %u/%u", type->name.c_str(), actor, probeNode, probePrev);
        }
        else if (it != lockPhases.end())
        {
            lockPhase = true;
            LockPhase& phase = it->second;
            bool released = ctx.r3.s32 > 0 && ctx.r3.u32 == LOCK_RELEASE;
            if (lockCancel.exchange(false))
            {
                // the special isn't charged: back to plain blocking (the block's own exits run again), and no new
                // try until special is let go (the game keeps reporting the press for a few frames)
                lockPhases.erase(it);
                lockRefused.insert(actor);
                lockState.store(0);
                if (std::getenv("COTT_SPECIES_PROBE"))
                    Log("[species] %s actor %08X lock phase cancelled: special not charged", type->name.c_str(), actor);
            }
            else if (ctx.r3.s32 > 0 && (ctx.r3.u32 == LOCK_HIT || ctx.r3.u32 == LOCK_UNJACK || ctx.r3.u32 == LOCK_BLOCKED))
            {
                lockPhases.erase(it);
                lockState.store(0);
                if (std::getenv("COTT_SPECIES_PROBE"))
                    Log("[species] %s actor %08X lock phase interrupted (%u)", type->name.c_str(), actor, ctx.r3.u32);
            }
            else if (probeNode != LOCK_NODE && probePrev != LOCK_NODE && !phase.inside)
                ctx.r3.u64 = LOCK_ENTER;          // still on its way in
            else
            {
                phase.inside = true;
                bool settled = NowMs() - phase.started > 250;
                bool pressed = special();
                bool tap = settled && pressed && !phase.pressed;   // the game keeps the event up a few frames
                if (settled && !phase.settled && type->lockFirst)
                    tap = true;                       // the first tap, now that targeting is on
                phase.settled = settled;
                phase.pressed = pressed;
                // only enemies are locks: the reticle on bare ground adds an entry with no actor
                cott::projectiles::PruneLocks();
                uint32_t locks = cott::projectiles::LockCount();
                if (locks > phase.locks)
                {
                    cott::cutscenes::PlayGameSound(ctx, base, "jacking_sfx", "reticule_lock", 1.0f);   // the game's lock sound
                    if (std::getenv("COTT_SPECIES_PROBE"))
                        Log("[species] %s actor %08X locked (%u)", type->name.c_str(), actor, locks);
                }
                phase.locks = locks;
                if (tap && locks < type->lockMax)
                {
                    cott::projectiles::RequestLock();
                    if (std::getenv("COTT_SPECIES_PROBE"))
                        Log("[species] %s actor %08X lock request (%u locked)", type->name.c_str(), actor, locks);
                }
                if (settled && (released || locks >= type->lockMax))
                {
                    ctx.r3.u64 = phase.exit;
                    cott::projectiles::SnapshotLocks();
                    lockState.store(2);
                    if (std::getenv("COTT_SPECIES_PROBE"))
                        Log("[species] %s actor %08X lock phase fires: %u lock(s), %s", type->name.c_str(), actor,
                            locks, released ? "block released" : "locks full");
                    lockPhases.erase(it);
                }
                else
                    ctx.r3.u64 = uint64_t(-1);    // stay in the block (its own exits wait)
            }
        }
    }
    // Guard attack: nothing else leaves the block and West is pressed -> the private guard exit.
    if (exit && type && !lockPhase && ctx.r3.s32 <= 0 && type->branches.count(GUARD) && Blocking(probeNode, probePrev))
    {
        PPCContext call = ctx;
        call.r3.u64 = actor;
        call.r4.u64 = INPUT_GROUND;
        call.r5.u64 = EVENT_LIGHT;
        __imp__sub_821A96C8(call, base);
        if (call.r3.u32 & 0xFF)
        {
            ctx.r3.u64 = GUARD_FIRST;
            guarding[actor] = std::chrono::steady_clock::now();
            if (std::getenv("COTT_SPECIES_PROBE"))
                Log("[species] %s actor %08X guard attack from %u/%u", type->name.c_str(), actor, probeNode, probePrev);
        }
    }
    // Guard walk: settle into the copied walking block instead of JackedBlockIdle - from JackedBlock (317) at once
    // (its intro plays the titan's whole Block clip, ~1 s before the stick could walk; the walking block stands in
    // the same clip), from JackedAttackBlocked (390) after its reaction (406).
    bool intro = exit && ctx.r3.s32 <= 0 && (probeNode == 317 || probePrev == 372);
    if (exit && type && !lockPhase && type->branches.count(WALK) && (intro || ctx.r3.u32 == 377 || ctx.r3.u32 == 406))
    {
        ctx.r3.u64 = WALK_FIRST;
        walking.insert(actor);
        if (std::getenv("COTT_SPECIES_PROBE"))
            Log("[species] %s actor %08X guard walk from %u/%u", type->name.c_str(), actor, probeNode, probePrev);
    }
    // The guard node (612) never reports a custom clip done, like the combo containers below: take its
    // ExitWhenDone (618) once the guard attack's timeline has played.
    if (exit && type && type->guardMs && ctx.r3.s32 <= 0 && probeNode == GUARD_FIRST + 1)
        if (auto g = guarding.find(actor); g != guarding.end() &&
            std::chrono::steady_clock::now() - g->second >= std::chrono::milliseconds(type->guardMs))
            ctx.r3.u64 = GUARD_LAST;
    if (exit && type && !lockPhase && type->branches.count(ROLL))
    {
        const uint32_t physics = LoadBE32(actor + 264);
        auto touches = [&](PPCFunc* check) {
            PPCContext call = ctx;
            call.r3.u64 = physics;
            check(call, base);
            return physics && (call.r3.u32 & 0xFF) != 0;
        };
        auto it = rolling.find(actor);
        if (it == rolling.end())
        {
            if (ctx.r3.s32 <= 0 && (probeNode == JACKED_GROUND || probeNode == JACKED_LOCO || probePrev == JACKED_LOCO) &&
                touches(__imp__sub_82141E58))
            {
                ctx.r3.u64 = GUARD_FIRST;
                guarding.erase(actor);
                rolling[actor] = {NowMs(), NowMs()};
                if (std::getenv("COTT_SPECIES_PROBE"))
                    Log("[species] %s actor %08X forced roll from %u/%u", type->name.c_str(), actor, probeNode, probePrev);
            }
        }
        else if (probeNode == GUARD_FIRST + 1)
        {
            rollGoesOn.store(false);
            const int64_t now = NowMs();
            const uint32_t clock = LoadBE32(LoadBE32(actor + 232) + 28) + 132;
            PPCRegister t;
            t.u32 = LoadBE32(clock);
            // The timeline's rounds written into the node are over: start it again.
            const bool again = ctx.r3.s32 <= 0 && type->rollSeconds > 0 && t.f32 >= type->rollSeconds;
            if (touches(__imp__sub_82141E58))
                it->second.slid = now;
            else if (ctx.r3.s32 <= 0 && now - it->second.started > ROLL_MIN_MS && now - it->second.slid > ROLL_OFF_MS &&
                     touches(__imp__sub_82141F08))
            {
                ctx.r3.u64 = GUARD_LAST;
                if (std::getenv("COTT_SPECIES_PROBE"))
                    Log("[species] %s actor %08X forced roll ends after %lld ms", type->name.c_str(), actor,
                        (long long)(now - it->second.started));
            }
            if (again && ctx.r3.s32 <= 0)
            {
                ctx.r3.u64 = GUARD_FIRST;
                rollGoesOn.store(true);
            }
        }
    }
    inside = false;
    // A private B/C container (508/516) never reports its step done for a custom clip, so its ExitWhenDone
    // (525/523) never fires and the titan and Crash freeze. Take that exit once the step's timeline has played.
    if (exit && chain && ctx.r3.s32 <= 0 && (probeNode == 508 || probeNode == 516) &&
        chain->step < type->stepMs.size() && type->stepMs[chain->step] &&
        std::chrono::steady_clock::now()-chain->started >= std::chrono::milliseconds(type->stepMs[chain->step]))
        ctx.r3.u64 = probeNode == 516 ? 523 : 525;
    static const bool exitProbe = std::getenv("COTT_EXIT_PROBE") != nullptr;
    if (exitProbe && exit && chain)
        Log("[species] exitsel node %u prev %u button %c step %u -> %d", probeNode, probePrev,
            nextButton ? nextButton : '0', chain->step, ctx.r3.s32);
    inputActor = 0;
    // Strong's walking blend loops, so NodeIsDone never takes the normal
    // special exit. Let interrupts win, then return via the private exit at
    // the end of the configured clip. Never change stock selector results.
    if (chain && type->walkingBeam)
    {
        using Clock = std::chrono::steady_clock;
        bool phased = type->branches.count(21000) && type->beamStartMs>0;
        if (!exit && ctx.r3.u32==669)
        {
            chain->inBeam = phased && chain->enteringBeam;
            chain->enteringBeam = false;
            auto ms = !phased ? type->specialMs : chain->inBeam ?
                type->specialMs-type->beamStartMs : type->beamStartMs;
            chain->beamEnd = Clock::now()+std::chrono::milliseconds(ms);
        }
        else if (!exit && ctx.r3.s32>0 && ctx.r3.u32!=671)
        {
            chain->beamEnd = {};
            chain->inBeam = chain->enteringBeam = false;
        }
        else if (exit && chain->beamEnd!=Clock::time_point{})
        {
            if (ctx.r3.s32<=0 && Clock::now()>=chain->beamEnd)
                ctx.r3.u64 = 670;
            if (ctx.r3.s32>0)
            {
                chain->enteringBeam = phased && !chain->inBeam && ctx.r3.u32==670;
                chain->beamEnd = {};
            }
        }
    }
    if (actor && ctx.r3.s32 > 0)
    {
        uint32_t n = ctx.r3.u32;
        ctx.r3.u64 = index(Data().shifted, n);
        if ((!type || !type->branches.count(n)) && std::getenv("COTT_SPECIES_PROBE"))
            Log("[species] %s actor %08X shared %u t %lld", type ? type->name.c_str() : "stock", actor, n, (long long)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());
        uint32_t stepVoice = 0;
        if (const uint32_t step = type && n >= STEP_FIRST && n <= STEP_LAST ? cott::behavior::ComboStep(actor) : 0)
        {
            const uint32_t copy = STEP + STEP_SPAN * step + n - STEP_FIRST;
            if (type->branches.count(copy))
            {
                if (!exit && (n == 75 || n == 76)) stepVoice = step == 1 ? 80 : step == 2 ? 517 : 30000 + 2 * step;
                n = copy;
            }
        }
        if (type && guarding.count(actor))
        {
            // Stay on the private copy (its blocks and exits) until the titan picks anything else.
            if (n >= GUARD_FIRST && n <= GUARD_LAST && type->branches.count(GUARD + n - GUARD_FIRST))
                n = GUARD + n - GUARD_FIRST;
            else if (!exit)
                guarding.erase(actor);
        }
        if (type && rolling.count(actor))
        {
            if (n >= GUARD_FIRST && n <= GUARD_LAST && type->branches.count(ROLL + n - GUARD_FIRST))
                n = ROLL + n - GUARD_FIRST;
            else if (!exit)
                rolling.erase(actor);
        }
        if (type && walking.count(actor))
        {
            if (n >= WALK_FIRST && n <= WALK_LAST && type->branches.count(WALK + n - WALK_FIRST))
                n = WALK + n - WALK_FIRST;
            else if (!exit)
                walking.erase(actor);
        }
        if (type && (n==JACK_FIRST || n==JACK_OTHER || n==JACK_NORMAL))
        {
            uint32_t pick = JackPresentation(type->name, type->slowMo, n);
            if (type->branches.count(pick))
                n = pick;
        }
        if (type && type->branches.count(n))
        {
            if (exit && (n==789 || n==912 || n==925 || n==938))
                recovering = actor;
            else if (!exit && recovering == actor)
            {
                if (n==816 && type->branches.count(20000))
                    n = 20000;
                recovering = 0;
            }
            uint32_t audioNode = stepVoice ? stepVoice : n;
            if (chain)
            {
                if (chain->inBeam && n>=669 && n<=671 && type->branches.count(21000+n-669))
                    audioNode = n = 21000+n-669;
                if (exit && (n==507 || n==515)) chain->pending = next();
                if (!exit && (n==506 || n==509 || n==517))
                {
                    chain->step = n==506 ? 0 : n==517 ? 2 : chain->pending;
                    chain->started = std::chrono::steady_clock::now();
                }
                if (n==509 || n==510)
                {
                    auto id = 30000+2*chain->step+(n-509);
                    if (type->branches.count(id))
                    {
                        if (n==509) audioNode = chain->step==0 ? 506 : chain->step==2 ? 517 : id;
                        n = id;
                    }
                }
            }
            ctx.r3.u64 = type->branches.at(n);
            if (!exit || n==79)
                if (auto sound = type->sounds.find(audioNode); sound != type->sounds.end())
                    nextEffect.store(&sound->second);
            if (!exit)
                if (auto audio = type->voices.find(audioNode); audio != type->voices.end())
                    nextClip.store(&audio->second);
            if (std::getenv("COTT_SPECIES_PROBE"))
            {
                Log("[species] %s actor %08X branch %u -> %u%s t %lld", type->name.c_str(), actor, n, ctx.r3.u32, exit ? " exit" : "", (long long)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());
                if (n==1054)
                    ProbeSpikeCount("spawn");
            }
        }
    }
}

// The row of stars over a titan that is being hit (CJackingBehaviour's stamina). The game puts it on top of the physics
// body (twice the ellipsoid's half height above the feet) at 1x, over bodies higher than 4 units 1.5x and over 6 units
// 2x. It draws them all in one go, four corners each: bottom, top, bottom, top, 16 bytes apart. RESEARCH section 63.
static thread_local int starCorner = -1;     // corners written so far; -1: not drawing them

PPC_FUNC(sub_82120EF8)
{
    starCorner = Data().types.empty() ? -1 : 0;
    __imp__sub_82120EF8(ctx, base);
    starCorner = -1;
}

PPC_FUNC(sub_820A71C8)
{
    if (starCorner >= 0 && starCorner++ % 4 == 0)
    {
        constexpr uint32_t SHOWN = 0x8245BA78;      // the CJackingBehaviours to draw, in this order; +28 = the actor
        const uint32_t jacking = LoadBE32(SHOWN + 4 * ((starCorner - 1) / 4));
        const uint32_t actor = jacking ? LoadBE32(jacking + 28) : 0, at = ctx.r4.u32;
        const Species* type = actor ? TypeOf(actor) : nullptr;
        if (type && (type->starSize != 1 || type->starLift != 0))
        {
            float v[4][3];
            for (int i = 0; i < 4; i++)
                for (int k = 0; k < 3; k++)
                    v[i][k] = std::bit_cast<float>(LoadBE32(at + 16 * i + 4 * k));
            for (int k = 0; k < 3; k++)
            {
                const float middle = (v[0][k] + v[2][k]) / 2, lift = k == 1 ? type->starLift : 0;
                for (int i = 0; i < 4; i++)
                    StoreBE32(at + 16 * i + 4 * k,
                              std::bit_cast<uint32_t>(middle + (v[i][k] - middle) * type->starSize + lift));
            }
        }
        static const bool probe = std::getenv("COTT_SPECIES_PROBE") != nullptr;
        static int drawn = 0;
        if (probe && actor && drawn++ % 30 == 0)
        {
            auto f = [&](int i, int k) { return std::bit_cast<float>(LoadBE32(at + 16 * i + 4 * k)); };
            Log("[species] star row %s up %.2f high %.2f wide %.2f", type ? type->name.c_str() : "stock",
                f(0, 1) - std::bit_cast<float>(LoadBE32(LoadBE32(actor + 44) + 52)),
                std::hypot(f(1, 0) - f(0, 0), f(1, 1) - f(0, 1), f(1, 2) - f(0, 2)),
                std::hypot(f(2, 0) - f(0, 0), f(2, 1) - f(0, 1), f(2, 2) - f(0, 2)));
        }
    }
    __imp__sub_820A71C8(ctx, base);
}

PPC_FUNC(sub_82199E50) { SelectStrong(ctx, base, false); }
PPC_FUNC(sub_82191590) { SelectStrong(ctx, base, true); }


bool cott::species::RollGoesOn() { return rollGoesOn.load(); }

int cott::species::LockState() { return lockState.load(); }

void cott::species::CancelLock() { lockCancel.store(true); }
