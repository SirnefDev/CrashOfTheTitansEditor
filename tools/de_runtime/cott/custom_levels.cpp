// Crash of the Titans editor: the custom levels' chapter select (custom_levels.h), a copy of the game's own episode
// screen. All on the game thread except FilterGameInput (input thread), which only raises g_switch /
// g_random.
//
// Game facts used (reverse-engineered from the recompiled code, docs/RESEARCH.md section 26):
//   frontend nodes 575 HUBScreen (its doll blocks 576-595 = episodes 0-19), 1064 CrashStatsScreen, 1175 results;
//   HUB exits 602 ExitNext / 603 ExitPrevious (both re-enter 575; their snippets call Increment / Decrement-
//   HUBEpisodeMenuIndex = sub_821D8788 / sub_821D87E0), 607 ExitUnlocked (REPLAY CHAPTER), 51 SkipToLevel after
//   Frontend:StartLevel(index) (sub_820F5D58);
//   the managers 0x824A7A24 (manager m at +(m + 7) * 4): frontend manager 6, its HUB episode index at +16612;
//   level index +24, level objects +156, count +316, name at level+32; manager 16 = stats, int stat s of class c at
//   +((c * 93 + s + 114) * 4);
//   NextLevelIsUnlocked = sub_820F60E0 (RB is offered when it says so);
//   the Frontend tree's branch conditions sub_820F6420(tree, record, current): HUBScreen's doll block is the child
//   576 + i whose condition "GetHUBEpisodeMenuIndex() == i" holds;
//   a HUB doll (sub_820B0F58, the doll object in r3): type at +36 (1 = LEVEL COMPLETE), doll model index at +76
//   (3 gold, 4 silver, 5 bronze, 6 wood); sub_821D8FA0(r4 = index) gives the package of a doll's texture,
//   sub_821D8FC0 its texture's name object (8 bytes: the 64-bit name hash, h = h * 65599 ^ c).
//   The results screen's rating counts the targets reached (minions, spybots, combo): 0 completed ... 3 gold.

#include "custom_levels.h"
#include "../diagnostics.h"
#include "../fs/vfs.h"
#include "../kernel/kernel.h"
#include "../kernel/memory.h"
#include "../platform/platform.h"

#include <algorithm>
#include <atomic>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <random>
#include <sstream>
#include <string>
#include <vector>

PPC_EXTERN_FUNC(sub_820F5D58);  // Frontend:StartLevel(tree, index)
PPC_EXTERN_FUNC(sub_821FB4F0);  // the managers; sub_821FA440(them, 6) = the frontend manager
PPC_EXTERN_FUNC(sub_821FA440);
PPC_EXTERN_FUNC(sub_821DB280);  // the menus' "next" move sound

extern "C" PPC_FUNC(__imp__sub_820F60E0);  // NextLevelIsUnlocked
extern "C" PPC_FUNC(__imp__sub_821D8788);  // IncrementHUBEpisodeMenuIndex
extern "C" PPC_FUNC(__imp__sub_821D87E0);  // DecrementHUBEpisodeMenuIndex
extern "C" PPC_FUNC(__imp__sub_820F6420);  // the Frontend tree's branch conditions
extern "C" PPC_FUNC(__imp__sub_820B0F58);  // a HUB voodoo doll's update
extern "C" PPC_FUNC(__imp__sub_821D8FA0);  // doll index -> its texture's package
extern "C" PPC_FUNC(__imp__sub_821D8FC0);  // doll index -> its texture's name
extern "C" PPC_FUNC(__imp__sub_820B1A10);  // the episode screen's update (arrows, picture, texts)
extern "C" PPC_FUNC(__imp__sub_820B0E20);  // is a HUB doll unlocked (type +36, level +40)
extern "C" PPC_FUNC(__imp__sub_82213940);  // IsLevelUnlocked(index): the RB arrow asks it for the next episode
PPC_EXTERN_FUNC(sub_822139C8);             // the last unlocked episode's HUB index
PPC_EXTERN_FUNC(sub_822F1DE8);             // layer, r4 = name hash -> its text element
PPC_EXTERN_FUNC(sub_822EF8E8);             // text element, r4 = text key -> shows that text

namespace fs = std::filesystem;

namespace cott::custom_levels
{
    namespace
    {
        constexpr uint32_t NODE_HUB = 575, NODE_IN_GAME = 630, NODE_RUNNING = 638, NODE_RESULTS = 1175,
                            FIRST_BLOCK = 576, LAST_BLOCK = 595;
        constexpr int32_t EXIT_SKIP_TO_LEVEL = 51, EXIT_NEXT = 602, EXIT_PREVIOUS = 603, EXIT_REPLAY = 607;
        constexpr uint32_t MANAGERS = 0x824A7A24, LEVEL_INDEX = 24, LEVELS = 156, LEVEL_COUNT = 316, LEVEL_NAME = 32;
        constexpr uint32_t MAX_LEVELS = (LEVEL_COUNT - LEVELS) / 4;
        constexpr uint32_t FRONTEND = 6, STATS = 16, HUB_INDEX = 16612;
        constexpr uint32_t STAT_FODDER = 82, STAT_SPYBOTS = 47, STAT_COMBO = 3;
        constexpr int32_t STORY = 20;                // HUB index of custom level k = STORY + k
        constexpr uint32_t DOLL_TYPE = 36, DOLL_MODEL = 76, TYPE_LEVEL_COMPLETE = 1;
        constexpr int32_t DOLL_GOLD = 3, DOLL_WOOD = 6, DOLL_PURPLE = 200;  // 200: ours, past the game's 48
        constexpr const char* PURPLE_TEXTURE = "c_voodooFE_cone_purple.tga";

        struct Level
        {
            std::string level;
            uint32_t block = 0;                      // its doll block's record in Frontend.bfig
            int minions = 0, spybots = 0, combo = 0;
        };

        std::mutex g_mutex;
        bool g_loaded = false;
        std::vector<Level> g_levels;
        std::map<std::string, int> g_tiers;          // level -> best tier (0 completed ... 3 gold); absent = never
        std::atomic<uint32_t> g_node{ 0 };
        uint32_t g_lastNode = 0;
        std::atomic<bool> g_switch{ false };         // X / B: open or close the custom levels' screen
        std::atomic<bool> g_random{ false };         // Y on the custom levels' screen: play one of them
        std::atomic<bool> g_sound{ false };
        int32_t g_target = -1;                       // the HUB index the coming ExitNext goes to
        int32_t g_storyIndex = 0;                    // the episode to come back to
        uint16_t g_lastButtons = 0;
        uint16_t g_swallow = 0;                      // the switch's button, hidden from the game until released
        uint32_t g_purpleName = 0;                   // guest: the purple texture's name object

        std::string Trim(const std::string& s)
        {
            size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
            return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
        }

        fs::path TiersFile() { return vfs::UserDataDir() / "cott_custom_levels.txt"; }

        void Load()
        {
            if (g_loaded)
                return;
            g_loaded = true;
            for (const vfs::ModInfo& mod : vfs::Mods())
            {
                std::ifstream in(mod.root / "cott" / "custom_levels.txt");
                for (std::string line; in && std::getline(in, line);)
                {
                    if (Trim(line).empty() || line[0] == '#')
                        continue;
                    std::vector<std::string> f;
                    std::stringstream stream(line);
                    for (std::string field; std::getline(stream, field, '\t');)
                        f.push_back(Trim(field));
                    if (f.size() < 5 || f[0].empty())
                        continue;
                    if (std::any_of(g_levels.begin(), g_levels.end(), [&](const Level& l) { return l.level == f[0]; }))
                        continue;
                    g_levels.push_back({ f[0], uint32_t(strtoul(f[1].c_str(), nullptr, 10)), atoi(f[2].c_str()),
                                         atoi(f[3].c_str()), atoi(f[4].c_str()) });
                }
            }
            std::ifstream tiers(TiersFile());
            for (std::string line; std::getline(tiers, line);)
            {
                size_t tab = line.find('\t');
                if (tab != std::string::npos && line[0] != '#')
                    g_tiers[Trim(line.substr(0, tab))] = atoi(line.c_str() + tab + 1);
            }
            Log("[cott] custom levels: %zu (X on the episode screen)", g_levels.size());
        }

        int32_t Count()
        {
            std::lock_guard lock(g_mutex);
            Load();
            return int32_t(g_levels.size());
        }

        void SaveTiers()
        {
            std::ofstream out(TiersFile(), std::ios::trunc);
            out << "# best tier reached per custom level (0 completed, 1 bronze, 2 silver, 3 gold)\n";
            for (const auto& [level, tier] : g_tiers)
                out << level << '\t' << tier << '\n';
        }

        uint32_t Manager(uint32_t m) { return LoadBE32(MANAGERS + (m + 7) * 4); }

        int32_t HubIndex()
        {
            uint32_t fm = Manager(FRONTEND);
            return fm ? int32_t(LoadBE32(fm + HUB_INDEX)) : 0;
        }

        // The custom level the HUB shows (-1: an episode).
        int32_t Shown()
        {
            int32_t k = HubIndex() - STORY;
            return k >= 0 && k < Count() ? k : -1;
        }

        std::vector<std::string> GameLevels()
        {
            std::vector<std::string> names;
            uint32_t count = LoadBE32(MANAGERS + LEVEL_COUNT);
            if (count > MAX_LEVELS)
                return names;
            for (uint32_t i = 0; i < count; i++)
            {
                uint32_t level = LoadBE32(MANAGERS + LEVELS + 4 * i);
                uint32_t name = level ? LoadBE32(level + LEVEL_NAME) : 0;
                names.push_back(name ? std::string(reinterpret_cast<const char*>(g_memory.Translate(name))) : std::string());
            }
            return names;
        }

        int32_t GameLevelIndex(const std::string& name)
        {
            std::vector<std::string> levels = GameLevels();
            for (size_t i = 0; i < levels.size(); i++)
                if (plat::CompareNoCase(levels[i].c_str(), name.c_str()) == 0)
                    return int32_t(i);
            return -1;
        }

        int32_t Stat(uint32_t stat)
        {
            uint32_t stats = Manager(STATS);
            return stats ? int32_t(LoadBE32(stats + (0 * 93 + stat + 114) * 4)) : 0;
        }

        void RecordResults()
        {
            uint32_t index = LoadBE32(MANAGERS + LEVEL_INDEX);
            std::vector<std::string> levels = GameLevels();
            if (index >= levels.size())
                return;
            const std::string& name = levels[index];
            auto it = std::find_if(g_levels.begin(), g_levels.end(), [&](const Level& l) { return plat::CompareNoCase(l.level.c_str(), name.c_str()) == 0; });
            if (it == g_levels.end())
                return;
            int fodder = Stat(STAT_FODDER), spybots = Stat(STAT_SPYBOTS), combo = Stat(STAT_COMBO);
            int tier = (fodder >= it->minions) + (spybots >= it->spybots) + (combo >= it->combo);
            auto best = g_tiers.find(it->level);
            Log("[cott] %s complete: minions %d/%d, spybots %d/%d, combo %d/%d -> tier %d%s", it->level.c_str(), fodder, it->minions,
                spybots, it->spybots, combo, it->combo, tier, best != g_tiers.end() && best->second >= tier ? " (best stays)" : " (new best)");
            if (best == g_tiers.end() || tier > best->second)
            {
                g_tiers[it->level] = tier;
                SaveTiers();
            }
        }

        // The REPLAY CHAPTER doll of custom level k: purple until completed, then the tier's cone.
        int32_t ReplayDoll(int32_t k)
        {
            std::lock_guard lock(g_mutex);
            auto it = g_tiers.find(g_levels[k].level);
            return it == g_tiers.end() ? DOLL_PURPLE : DOLL_WOOD - std::clamp(it->second, 0, 3);
        }

        uint64_t NameHash(const char* name)        // the game's 64-bit name hash (sub_822845A0)
        {
            uint64_t h = 0;
            for (const char* c = name; *c; c++)
                h = (h * 65599) ^ uint64_t(int64_t(int8_t(*c)));
            return h;
        }

        uint32_t TextKey(const char* name)         // a text bible key (tools/cotlib/textbible.py)
        {
            uint32_t v = 0;
            for (const char* c = name; *c; c++)
                v = (v * 64 + uint8_t(*c)) % 65599;
            return v;
        }

        // The level being played decides the page the HUB opens on afterwards, however it was started (Test Level and
        // the console don't come through the HUB): its own page, or for a story level never a custom level's.
        void FollowLevel()
        {
            uint32_t fm = Manager(FRONTEND), index = LoadBE32(MANAGERS + LEVEL_INDEX);
            std::vector<std::string> levels = GameLevels();
            if (!fm || index >= levels.size() || g_levels.empty())
                return;
            int32_t hub = int32_t(LoadBE32(fm + HUB_INDEX));
            for (size_t k = 0; k < g_levels.size(); k++)
                if (plat::CompareNoCase(g_levels[k].level.c_str(), levels[index].c_str()) == 0)
                {
                    if (hub < STORY)
                        g_storyIndex = hub;
                    StoreBE32(fm + HUB_INDEX, uint32_t(STORY + int32_t(k)));
                    return;
                }
            if (hub >= STORY)
                StoreBE32(fm + HUB_INDEX, uint32_t(g_storyIndex));
        }

        // Y on the custom levels' screen: one of them, not the one shown (-1: there is no other).
        int32_t RandomLevel(int32_t shown)
        {
            std::vector<int32_t> others;
            {
                std::lock_guard lock(g_mutex);
                for (int32_t k = 0; k < int32_t(g_levels.size()); k++)
                    if (k != shown && GameLevelIndex(g_levels[k].level) >= 0)
                        others.push_back(k);
            }
            if (others.empty())
                return -1;
            static std::mt19937 s_random{ std::random_device{}() };
            return others[std::uniform_int_distribution<size_t>(0, others.size() - 1)(s_random)];
        }

        thread_local int32_t t_arrowNext = -1;     // in the screen's update on a custom level: 1 = one after it
        thread_local uint32_t t_dollType = 0;      // the doll the screen's update asked about (its type)

        uint32_t PurpleName()
        {
            if (!g_purpleName)
            {
                uint64_t h = 0;
                h = NameHash(PURPLE_TEXTURE);
                g_purpleName = GuestAlloc(8);
                StoreBE64(g_purpleName, h);
            }
            return g_purpleName;
        }
    }

    void NoteFrontendNode(uint32_t node)
    {
        std::lock_guard lock(g_mutex);
        Load();
        uint32_t last = g_lastNode;
        g_lastNode = node;
        g_node = node;
        if (node == NODE_RESULTS && last != NODE_RESULTS)
            RecordResults();
        if (node != last && (node == NODE_IN_GAME || node == NODE_RUNNING || node == NODE_RESULTS))
            FollowLevel();
    }

    int32_t OverrideExit(PPCContext& ctx, uint8_t* base, uint32_t tree, uint32_t node, int32_t exit)
    {
        if (node != NODE_HUB)
            return exit;
        int32_t shown = Shown();
        if (g_switch.exchange(false))
        {
            int32_t n = Count();
            if (shown >= 0)
                g_target = g_storyIndex;             // back to the episode it was opened from
            else if (n > 0)
            {
                g_storyIndex = HubIndex();
                g_target = STORY;
            }
            else
                return exit;
            g_sound = true;
            Log("[cott] episode screen: %s", shown >= 0 ? "back to the episodes" : "the custom levels");
            return EXIT_NEXT;                        // re-enters the screen; the increment goes to g_target
        }
        bool random = g_random.exchange(false);
        if (shown < 0)
            return exit;
        if (exit == EXIT_PREVIOUS && shown == 0)
            return -1;                               // the first custom level: nothing before it here
        if (random)
            shown = RandomLevel(shown);
        if (shown >= 0 && (random || exit == EXIT_REPLAY))
        {
            std::string name;
            {
                std::lock_guard lock(g_mutex);
                name = g_levels[shown].level;
            }
            int32_t index = GameLevelIndex(name);
            if (index < 0)
            {
                Log("[cott] %s is not in the game's level list (is its mod enabled?)", name.c_str());
                return -1;
            }
            PPCContext call = ctx;
            call.r3.u64 = tree;
            call.r4.s64 = index;
            sub_820F5D58(call, base);
            Log("[cott] %s %s (level %d)", random ? "RANDOM LEVEL" : "REPLAY CHAPTER", name.c_str(), index);
            g_sound = random;
            return EXIT_SKIP_TO_LEVEL;
        }
        return exit;
    }

    void FilterGameInput(XINPUT_GAMEPAD& pad, bool poll)
    {
        uint16_t buttons = pad.wButtons;
        if (poll)
        {
            uint16_t pressed = buttons & ~g_lastButtons;
            g_lastButtons = buttons;
            g_swallow &= buttons;
            if (g_node == NODE_HUB)
            {
                bool custom = HubIndex() >= STORY;
                uint16_t key = (pressed & XINPUT_GAMEPAD_X) ? XINPUT_GAMEPAD_X
                             : (custom && (pressed & XINPUT_GAMEPAD_B)) ? XINPUT_GAMEPAD_B : 0;
                if (key)
                {
                    g_switch = true;
                    g_swallow |= key;
                }
                else if (custom && (pressed & XINPUT_GAMEPAD_Y))
                {
                    g_random = true;                 // (the game's own Y starts a level of the story)
                    g_swallow |= XINPUT_GAMEPAD_Y;
                }
            }
        }
        if (g_node == NODE_HUB)
            pad.wButtons &= ~XINPUT_GAMEPAD_X;       // X is the switch's (the HUB has no use for it)
        pad.wButtons &= ~g_swallow;
    }

    void RunPending(PPCContext& ctx, uint8_t* base)
    {
        if (!g_sound.exchange(false))
            return;
        PPCContext call = ctx;
        sub_821FB4F0(call, base);
        call.r4.s64 = FRONTEND;
        sub_821FA440(call, base);
        sub_821DB280(call, base);
    }
}

using namespace cott::custom_levels;

// RB: inside the custom levels, while there is a next one.
PPC_FUNC(sub_820F60E0)
{
    int32_t shown = Shown();
    if (shown < 0)
    {
        __imp__sub_820F60E0(ctx, base);
        return;
    }
    ctx.r3.u64 = shown + 1 < Count() ? 1 : 0;
}

// ExitNext's IncrementHUBEpisodeMenuIndex (r3 = frontend manager): X's switch, or the next custom level.
PPC_FUNC(sub_821D8788)
{
    uint32_t fm = ctx.r3.u32;
    int32_t index = int32_t(LoadBE32(fm + HUB_INDEX));
    if (g_target >= 0)
    {
        StoreBE32(fm + HUB_INDEX, uint32_t(g_target));
        g_target = -1;
        ctx.r3.u64 = 1;
        return;
    }
    if (index >= STORY)
    {
        bool more = index + 1 - STORY < Count();
        if (more)
            StoreBE32(fm + HUB_INDEX, uint32_t(index + 1));
        ctx.r3.u64 = more ? 1 : 0;
        return;
    }
    __imp__sub_821D8788(ctx, base);
}

// ExitPrevious's DecrementHUBEpisodeMenuIndex: inside the custom levels.
PPC_FUNC(sub_821D87E0)
{
    uint32_t fm = ctx.r3.u32;
    int32_t index = int32_t(LoadBE32(fm + HUB_INDEX));
    if (index >= STORY)
    {
        bool more = index > STORY;
        if (more)
            StoreBE32(fm + HUB_INDEX, uint32_t(index - 1));
        ctx.r3.u64 = more ? 1 : 0;
        return;
    }
    __imp__sub_821D87E0(ctx, base);
}

// HUBScreen's doll block: the custom level's own block (an episode block's copy with its two dolls).
PPC_FUNC(sub_820F6420)
{
    uint32_t record = ctx.r4.u32;
    if (record >= FIRST_BLOCK && record <= LAST_BLOCK)
    {
        int32_t shown = Shown();
        if (shown >= 0)
        {
            uint32_t block;
            {
                std::lock_guard lock(g_mutex);
                block = g_levels[shown].block;
            }
            ctx.r3.s64 = record == FIRST_BLOCK && block ? int64_t(block) : -1;
            return;
        }
    }
    __imp__sub_820F6420(ctx, base);
}

// The REPLAY CHAPTER doll of a custom level: its own tier (the game's ratings have room for 20 episodes).
PPC_FUNC(sub_820B0F58)
{
    uint32_t doll = ctx.r3.u32;
    __imp__sub_820B0F58(ctx, base);
    int32_t shown = Shown();
    if (shown >= 0 && LoadBE32(doll + DOLL_TYPE) == TYPE_LEVEL_COMPLETE)
    {
        int32_t model = int32_t(LoadBE32(doll + DOLL_MODEL));
        if ((model >= DOLL_GOLD && model <= DOLL_WOOD) || model == DOLL_PURPLE)
            StoreBE32(doll + DOLL_MODEL, uint32_t(ReplayDoll(shown)));
    }
}

// The purple doll: the wood doll's package, with its own texture (added to it by the editor).
PPC_FUNC(sub_821D8FA0)
{
    if (ctx.r4.s32 == DOLL_PURPLE)
        ctx.r4.s64 = DOLL_WOOD;
    __imp__sub_821D8FA0(ctx, base);
}

PPC_FUNC(sub_821D8FC0)
{
    if (ctx.r4.s32 == DOLL_PURPLE)
    {
        ctx.r3.u64 = PurpleName();
        return;
    }
    __imp__sub_821D8FC0(ctx, base);
}

// The episode screen's update: on a custom level the LB arrow shows when there is one before it and the RB arrow
// when there is one after it; the bottom row's texts say what X, B and Y do there (hubmenu.py).
PPC_FUNC(sub_820B1A10)
{
    uint32_t screen = ctx.r3.u32;
    int32_t shown = Shown(), n = Count();
    t_arrowNext = shown >= 0 ? (shown + 1 < n ? 1 : 0) : -1;
    t_dollType = 0;
    PPCContext saved = ctx;
    __imp__sub_820B1A10(ctx, base);
    t_arrowNext = -1;
    if (n <= 0)
        return;
    // REPLAY CHAPTER of a custom level never completed: NOT COMPLETED over REPLAY EPISODE (UnlockableStatus)
    uint32_t status = LoadBE32(screen + 44);
    if (shown >= 0 && t_dollType == TYPE_LEVEL_COMPLETE && status && ReplayDoll(shown) == DOLL_PURPLE)
    {
        PPCContext call = saved;
        call.r3.u64 = status;
        call.r4.u64 = TextKey("Cott_HUB_Not_Completed");
        sub_822EF8E8(call, base);
    }
    if (shown == 0)
        for (uint32_t field : { 32u, 52u })     // LeftArrow, LeftArrowText: hidden
        {
            uint32_t element = LoadBE32(screen + field);
            if (element)
                *g_memory.Translate(element + 110) &= 0x7F;
        }
    uint32_t layer = LoadBE32(screen + 20);
    if (!layer)
        return;
    auto element = [&](const char* name)
    {
        PPCContext call = saved;
        call.r3.u64 = layer;
        call.r4.u64 = NameHash(name);
        sub_822F1DE8(call, base);
        return call.r3.u32;
    };
    auto show = [&](const char* name, const char* key)
    {
        if (uint32_t text = element(name))
        {
            PPCContext call = saved;
            call.r3.u64 = text;
            call.r4.u64 = TextKey(key);
            sub_822EF8E8(call, base);
        }
    };
    show("CottXText", shown >= 0 ? "Cott_HUB_Story_Levels" : "Cott_HUB_Custom_Levels");
    // B goes back to the episodes; Y plays another custom level (hidden when there is none). On the
    // episodes they get the game's own texts back: it sets them when its page is made, not at each episode.
    PPCContext unlocked = saved;
    sub_822139C8(unlocked, base);
    show("ExitGameText", shown >= 0 ? "FE_Button_Back_Text" : "FE_Button_Exit_Game_Text");
    show("ContinueStoryText", shown >= 0 ? "Cott_HUB_Random_Level"
                            : unlocked.r3.s32 == STORY - 1 ? "FE_Button_Random_Replay_Text" : "FE_Button_Continue_Story_Text");
    for (const char* name : { "ContinueStoryText", "ContinueStoryButton" })
        if (uint32_t y = element(name))
        {
            uint8_t* flags = g_memory.Translate(y + 110);
            *flags = shown >= 0 && n < 2 ? uint8_t(*flags & 0x7F) : uint8_t(*flags | 0x80);
        }
}

// A custom level's dolls are never locked (they stand for episode 1's in the shared block).
PPC_FUNC(sub_820B0E20)
{
    uint32_t type = LoadBE32(ctx.r3.u32 + DOLL_TYPE);
    t_dollType = type;
    if (type == TYPE_LEVEL_COMPLETE && Shown() >= 0)
    {
        ctx.r3.u64 = 1;
        return;
    }
    __imp__sub_820B0E20(ctx, base);
}

PPC_FUNC(sub_82213940)
{
    if (t_arrowNext >= 0)
    {
        ctx.r3.u64 = uint64_t(t_arrowNext);
        return;
    }
    __imp__sub_82213940(ctx, base);
}
