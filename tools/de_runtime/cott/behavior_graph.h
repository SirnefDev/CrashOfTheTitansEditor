#pragma once
// Behavior graphs of fully custom titans: the graph itself, without the game (behavior.cpp feeds it, once a frame).
// tools/cotlib/behavior.py writes the graphs; tools/tests/test_behavior.py runs this file on its own.
//
// Every wire carries a signal that is on or off. A node's input is on while any wire into it is on (AND: all).
//   radius  on while Crash is inside the radius (inverted: outside) around the titan, or, fixed, around where it spawned
//   walk    walks while its input is on, and at least `keep` seconds from when it came on
//   return  walks to where the titan spawned when its input comes on, all the way even if the signal is gone sooner (a
//           newer walk ends that); goes back there whenever it is moved while the input stays on
//   attack  attacks when its input is on; its output is on for one step when the attack has been performed
//   guard   guards for `a` seconds when its input is on; its output is on for one step when that time is over
//   damage, guardhit   on for one step when Crash hits the titan / hits its guard
//   detect  on for one step when Crash does something `mask` asks for, then not again for `a` seconds; while he goes
//           on doing it, once every `a` seconds
//   chance  rolls when its input comes on, and again every `every` seconds while it stays on; passes the signal on
//           until the next roll if the roll succeeds
// Two attacks (or guards, or walks and returns) wanted at once: the signal that came on last wins; of signals from the same step,
// the attack that was used longest ago. A signal that comes on during a guard ends it; one that was on before waits.
// While the titan reels from a hit its short signals wait too.
#include <algorithm>
#include <cstdint>
#include <functional>
#include <istream>
#include <map>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace cott::behavior
{
enum class Kind { Radius, Walk, Return, Attack, Guard, Damage, GuardHit, Detect, And, Or, Not, Chance };
enum class Move { None, Toward, Away, Home };
constexpr float PULSE_WAITS = 1.0f;     // how long a short signal keeps an attack wanted while the titan is busy
constexpr float AT_HOME = 0.5f;         // this close to where it spawned = back

struct Node
{
    Kind kind = Kind::Or;
    bool inverted = false, fixed = false;
    float a = 0, b = 0;                 // radius: metres | walk: stop distance, keep | attack: rest | chance: %, every
                                        // guard: seconds, pause | detect: seconds
    std::string attack;                 // step1.. / combo / heavy / special / guard
    int first = 0, last = 0;            // the combo steps it plays, 1.. (0: not a combo attack)
    uint32_t mask = 0;                  // detect: Crash's moves (cotlib/behavior.py BITS)
    std::vector<int> in;
};

struct Graph
{
    std::vector<Node> nodes;
    std::vector<int> order;             // sources before what they feed; a loop's last wire carries the last step's signal

    bool Waits(int i) const { return nodes[i].kind == Kind::Attack || nodes[i].kind == Kind::Guard; }

    void Sort()
    {
        order.clear();
        std::vector<char> seen(nodes.size(), 0);
        std::function<void(int)> visit = [&](int i) {
            if (seen[i]) return;
            seen[i] = 1;
            if (!Waits(i))              // an attack's output comes from the game, not from its input
                for (int j : nodes[i].in) visit(j);
            order.push_back(i);
        };
        for (int i = 0; i < int(nodes.size()); i++)
            if (!Waits(i)) visit(i);
        for (int i = 0; i < int(nodes.size()); i++) visit(i);
    }
};

struct NodeState
{
    bool in = false, out = false;
    bool passed = false;                // chance: the roll succeeded | return: on its way
    double since = -1e9;                // when the input last came on
    double rolled = -1e9;               // chance: last roll | detect: last signal
    double finished = -1e9;             // attack: when it last ended
    double started = -1e9;
    bool wanted = false;
    uint64_t fresh = 0;                 // step the input last came on
};

struct Order
{
    Move move = Move::None;
    float stop = 0;
    int attack = -1;                    // node to attack or guard with now (only when `ready`)
    bool lower = false;                 // the guard's time is over and nothing keeps it up
};

// What the game says.
struct World
{
    float distance = 0;
    float home = 0;                     // how far it is from where it spawned
    float crashHome = 0;                // how far Crash is from there
    bool ready = false;                 // the titan can start an attack or a guard
    int done = -1;                      // the attack node whose attack was just performed
    int guarding = -1;                  // the guard node whose guard is up
    bool reeling = false;               // hit, stunned, thrown
    bool hurt = false, blocked = false; // Crash just hit the titan / its guard
    uint32_t crash = 0;                 // what Crash is doing
};

struct State
{
    std::vector<NodeState> nodes;
    double time = 0;
    uint64_t step = 0;
    bool over = false;                  // the guard that is up has signalled that its time is over
};

// One step. `roll` returns 0..100.
inline Order Step(const Graph& g, State& s, float dt, const World& w, const std::function<float()>& roll)
{
    const int n = int(g.nodes.size());
    if (int(s.nodes.size()) != n)
        s.nodes.assign(n, {});
    s.time += dt;
    s.step++;
    const int up = w.guarding;
    const bool over = up >= 0 && s.time - s.nodes[up].started >= g.nodes[up].a;
    for (int i = 0; i < n; i++)
    {
        if (g.Waits(i))
            s.nodes[i].out = i == w.done || (i == up && over && !s.over);
        if (w.reeling && !s.nodes[i].in && s.nodes[i].since > s.nodes[i].started)
            s.nodes[i].since += dt;
    }
    if (over && !s.over)
    {
        s.over = true;
        s.nodes[up].finished = s.time;
    }
    for (int i : g.order)
    {
        const Node& node = g.nodes[i];
        NodeState& st = s.nodes[i];
        bool any = false, all = !node.in.empty();
        for (int j : node.in)
        {
            any |= s.nodes[j].out;
            all &= s.nodes[j].out;
        }
        const bool in = node.kind == Kind::And ? all : any;
        const bool rising = in && !st.in;
        if (rising)
        {
            st.since = s.time;
            st.fresh = s.step;
        }
        st.in = in;
        switch (node.kind)
        {
        case Kind::Radius: st.out = ((node.fixed ? w.crashHome : w.distance) <= node.a) != node.inverted; break;
        case Kind::And:
        case Kind::Or: st.out = in; break;
        case Kind::Not: st.out = !in; break;
        case Kind::Chance:
            if (rising || (in && s.time - st.rolled >= std::max(0.05f, node.b)))
            {
                st.rolled = s.time;
                st.passed = roll() < node.a;
            }
            st.out = in && st.passed;
            break;
        case Kind::Damage: st.out = w.hurt; break;
        case Kind::GuardHit: st.out = w.blocked; break;
        case Kind::Detect:
            st.out = (w.crash & node.mask) && s.time - st.rolled >= node.a;
            if (st.out) st.rolled = s.time;
            break;
        case Kind::Guard:
        case Kind::Attack: st.wanted = in || (st.since > st.started && s.time - st.since < PULSE_WAITS); break;
        case Kind::Walk: st.wanted = in || s.time - st.since < node.b; break;
        case Kind::Return:
            st.passed = (st.passed || in) && w.home > (st.passed ? AT_HOME : 2 * AT_HOME);
            st.wanted = in || st.passed;
            break;
        }
    }
    Order out;
    int walk = -1;
    for (int i = 0; i < n; i++)
    {
        const Node& node = g.nodes[i];
        NodeState& st = s.nodes[i];
        if (!st.wanted)
            continue;
        if ((node.kind == Kind::Walk || node.kind == Kind::Return) && (walk < 0 || st.fresh > s.nodes[walk].fresh))
            walk = i;
        const float rest = node.kind == Kind::Guard ? node.b : node.a;
        if (g.Waits(i) && w.ready && s.time - st.finished >= rest && (up < 0 || over || st.since > s.nodes[up].started))
        {
            const NodeState* best = out.attack < 0 ? nullptr : &s.nodes[out.attack];
            if (!best || st.fresh > best->fresh || (st.fresh == best->fresh && st.started < best->started))
                out.attack = i;
        }
    }
    if (walk >= 0)
    {
        const Node& node = g.nodes[walk];
        out.move = node.kind == Kind::Return ? (s.nodes[walk].passed ? Move::Home : Move::None) : node.inverted ? Move::Away : Move::Toward;
        out.stop = node.a;
        for (int i = 0; i < n; i++)
            if (g.nodes[i].kind == Kind::Return && s.nodes[i].fresh < s.nodes[walk].fresh)
                s.nodes[i].passed = false;
    }
    out.lower = over && out.attack < 0;
    return out;
}

inline void Started(State& s, int node)
{
    if (node < 0 || node >= int(s.nodes.size())) return;
    s.nodes[node].started = s.time;
    s.over = false;
}

inline void Finished(State& s, int node)
{
    if (node >= 0 && node < int(s.nodes.size())) s.nodes[node].finished = s.time;
}

// "titan <id>", then "node ..." and "wire <from> <to>" lines (0-based, in the order of the node lines).
// "spawn <its locator's name id> <titan> <node> <radius> ...": the radiuses one spawned enemy has instead of its titan's.
struct Spawned
{
    std::string titan;
    std::vector<std::pair<int, float>> radii;
};

inline std::map<uint64_t, Spawned> ReadSpawned(std::istream& in)
{
    std::map<uint64_t, Spawned> out;
    for (std::string line; std::getline(in, line);)
    {
        std::istringstream row(line);
        std::string word;
        uint64_t locator = 0;
        Spawned s;
        if (!(row >> word) || word != "spawn" || !(row >> std::hex >> locator >> std::dec >> s.titan))
            continue;
        int node;
        for (float radius; row >> node >> radius;)
            s.radii.emplace_back(node, radius);
        out[locator] = std::move(s);
    }
    return out;
}

inline Graph Adjusted(Graph g, const Spawned& s)
{
    for (auto [node, radius] : s.radii)
        if (node >= 0 && node < int(g.nodes.size()) && g.nodes[node].kind == Kind::Radius)
            g.nodes[node].a = radius;
    return g;
}

inline std::map<std::string, Graph> Read(std::istream& in)
{
    std::map<std::string, Graph> out;
    Graph* g = nullptr;
    for (std::string line; std::getline(in, line);)
    {
        std::istringstream row(line);
        std::string word, kind;
        row >> word;
        if (word == "titan" && row >> kind)
            g = &out[kind];
        else if (word == "node" && g && row >> kind)
        {
            Node n;
            if (kind == "radius") { n.kind = Kind::Radius; row >> n.a >> n.inverted >> n.fixed; }
            else if (kind == "walk") { n.kind = Kind::Walk; row >> n.inverted >> n.a >> n.b; }
            else if (kind == "return") n.kind = Kind::Return;
            else if (kind == "attack") { n.kind = Kind::Attack; row >> n.attack >> n.a >> n.first >> n.last; }
            else if (kind == "guard") { n.kind = Kind::Guard; row >> n.a >> n.b; }
            else if (kind == "damage") n.kind = Kind::Damage;
            else if (kind == "guardhit") n.kind = Kind::GuardHit;
            else if (kind == "detect") { n.kind = Kind::Detect; row >> n.mask >> n.a; }
            else if (kind == "chance") { n.kind = Kind::Chance; row >> n.a >> n.b; }
            else n.kind = kind == "and" ? Kind::And : kind == "not" ? Kind::Not : Kind::Or;
            g->nodes.push_back(n);
        }
        else if (word == "wire" && g)
        {
            int a = -1, b = -1;
            const int n = int(g->nodes.size());
            if (row >> a >> b && a >= 0 && b >= 0 && a < n && b < n)
                g->nodes[b].in.push_back(a);
        }
    }
    for (auto& [name, graph] : out)
        graph.Sort();
    return out;
}
}
