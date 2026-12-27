# Crash of the Titans Level Editor (Xbox 360)

A native desktop level editor for **Crash of the Titans (2007, Xbox 360, NTSC-U)**, driven entirely by the
game's own data. It comes with a mod launcher for playing the `.cott` mods made with it.

## Requirements
- Windows and [Python 3.12](https://www.python.org/downloads/) (tick **Add python.exe to PATH** while installing), then:
  ```
  pip install PySide6 moderngl numpy
  ```
- For the level editor, your own copy of the game: `Crash of the Titans (USA) (En,Fr,De,Es,It,Nl).iso`
  (SHA-1 `190136fcac3d0af2d326c235c7301cf4a3dda765`)
- Crash of the Titans: Definitive Edition is required to play or test levels. Set its install folder under **Test → Definitive Edition Settings**.

## Editor setup (once)
Open a command prompt in this folder and extract your ISO into `Data/Original`:
```
python tools/xiso.py extract "C:/path/to/your/Crash of the Titans.iso" Data/Original
```
The mod launcher doesn't need this step. The ISO and `Data/Original` are never written to. The editor's first start builds an asset index in
`Data/Cache` (about a minute).

## Run
Double-click **CotTEditor.exe** (level editor) or **CotTModLauncher.exe** (mod launcher) in this folder.
They need Python with `PySide6 moderngl numpy` installed; the .exe shows a message if not.
(Equivalent: `pythonw editor/CotTEditor.pyw`, `pythonw editor/CotTModLauncher.pyw`.)

## Startup updates
The Level Editor and Mod Launcher check GitHub's latest stable release in the background on startup.
**Download** opens the tagged ZIP in your browser. Close the yellow notice with **×** or Escape to skip
this session. No files are installed or overwritten. Offline starts and failed checks stay quiet.

## Projects
Your edits are kept in a project file (`Projects/<name>.cotproj`). **File** menu: **New Project…** (Ctrl+N),
**Open Project…** (Ctrl+O), **Recent Projects**, **Save Project** (Ctrl+S) and **Save Project As…** (Ctrl+Shift+S).
The editor reopens the last project you used; the window title shows its name (`*` = unsaved changes) and switching
projects asks to save first. Every save keeps the previous version in `Data/Backups`. The first time this version
starts, the old single project (`Data/Working/project.json`) is copied into `Projects/My Project.cotproj`; the old
file is left as it was. **Export Mod (.cott)** still packs the current project for the mod launcher.

## Navigating the editor
Use the left sidebar or **Alt+1** through **Alt+6** for Hierarchy, Objectives, Groups, Cameras,
Cutscenes and Titans. Select the active panel again to collapse it. **Ctrl+F** searches the hierarchy.

- **View** reopens panels, shows the Inspector, Asset Browser or Log, and resets the layout.
  **F11** hides the panels for a larger viewport. Press it again to restore them.
- **Add** groups models, lights, trigger volumes, checkpoints, death zones, level ends and mask grind zones.
  The toolbar's **+ Add** opens the same menu.
- **Level** switches levels (**Ctrl+G**), creates custom levels and updates lighting.
- **Gameplay** opens the objective, group, camera, cutscene and titan tools.
- **Test** sets or clears the test start, runs the level or game and opens Definitive Edition settings.

## Gameplay cameras
Use the **Cameras** panel with the editor's Definitive Edition runtime. Gameplay cameras are saved in
projects and exported in `.cott` mods.

1. Select an existing trigger box or click **+ Trigger volume**. Move, rotate and size the box to cover the play area.
2. Frame the shot as if Crash were at the centre of the box. Choose **Follow** or **Stick** and click **Add camera from view**.
3. Select the pink camera to edit its mode and trigger in the Inspector. Move it with W, turn it with E,
   or click **Use current view** to replace its pose.

**Follow** keeps the camera's offset from the trigger centre relative to Crash as he moves.
**Stick** keeps the camera at its authored world position. Both keep their original rotation.
Cutscenes take priority. Where boxes overlap, the first matching camera in the list wins.
Use **Move up** and **Move down** to change priority. Leaving all camera boxes restores the game's camera.

## Mask grind zones
**Add → Mask Grind Zone** places a box that forces Crash to mask grind, in story levels and custom levels
(Definitive Edition). On every floor inside it he hops onto Aku Aku and can't get off until he leaves the box, as
on the game's own slides; he can still steer and jump.

- Move, turn and size the box like a trigger volume. Cover the whole slide, also a little below its floor.
- Make it longer than 10 units along the way he goes: the hop onto the mask takes about 9.
- It works best on a slope.
- A titan Crash is riding walks through it as usual; a custom titan with **Forced Roll** rolls.
- **Surface** in the Inspector is what the mask kicks up: Ground (sparks and dust) or Water (spray).

## Teleports
**Add → Teleport** places a trigger box and an arrow, joined by a line. The box sends Crash to the arrow, and he comes
out facing the way it points. It works in story levels and custom levels.

- Move the arrow with W and turn it with E, like any object. **Select arrow** finds it, **Bring arrow to view centre**
  fetches it to where you are looking.
- **Mode → Fade to black**: he walks into the box, the screen fades out and back in at the arrow. A titan he rides comes along.
- **Mode → Mojo room**: the mojo rooms' portal stands in the box, and he presses its button (B) to go. Only on foot: on a
  titan the game says "You must enter the mojo room alone". **Select portal** to move it; keep it inside the box.
- For a way back, add a second teleport. Don't let an arrow end inside another fade box.
- Keep fade boxes away from the place where the level starts: teleporting while the level still loads can crash the game.
- Dying afterwards puts Crash back at the last checkpoint he touched; add a **Checkpoint** at the arrow if he should stay.

## Editing
| | |
|---|---|
| Replace (Ctrl+R) | Swap a prop, collectable or enemy for another asset. Position, spawn group and encounter stay. Enemies not loaded by the level are pre-loaded automatically. A spawn animation (*Opening move*) the new enemy doesn't have is dropped, because it can crash the game. |
| Duplicate (Ctrl+D) | Copy an object in place (an enemy copy joins the same group/encounter). |
| Copy / Paste (Ctrl+C / Ctrl+V) | Paste into this or another level (pastes at the surface in the centre of the view). Enemies join the group of the spawner you have selected. |
| Delete | Removes added objects, and also original props and enemy/collectable spawners (they are cut out of the level script on export). Deleted originals stay listed under *Deleted* in the hierarchy; select one and press **Restore**. Locators and trigger volumes can't be deleted (objectives and spawners refer to them by name). |
| Add → Trigger Volume (Ctrl+T) | Adds a trigger box at the centre of the view; move it (W) and size it (R or the Half size fields - the game measures volumes from the centre, so a half size
of 4 is an 8-unit-wide box; the 3D view draws the real extent). A volume only *starts* an objective; it does not keep
enemies inside it. In an objective, *Starts: when the player enters a trigger volume* → pick it, or press **New volume here**. |
| Groups (panel) | One list of named groups. Enemies: their spawn group, changed with the **Group** box in the Inspector. Objects (gates, crates…): **Add to group** in the Inspector or *Add selected* in the Groups panel; an object can be in several groups. Objectives use them: *defeat X from group*, *destroy X objects from group*, *send OPEN to every object in group*. |
| Asset browser | Double-click = add to level; right-click = add / replace selected. Search also matches instance names (e.g. "FallingTree"). |
| Export Mod (Ctrl+E) | Name, author, version and description → a `.cott` file in `Mods/`. |

## Objectives & battles (Gameplay → "Objectives / Battles")
A level's gameplay is a set of *objectives* that all run in parallel from level load; each waits for something
(`WAIT_…`) and then does things (`DO_…`). Custom objectives are compiled into the level's own `objectives.lua`.

1. **New ▾** → *Battle* (defeat all), *Wave battle* (infinite spawns until X defeated), *Destroy objects* or *Empty*.
2. **Starts**: after another objective (default: the level's intro cinematic `NIS01` – enemies are pre-loaded when
   the objective starts, and pre-loading during the intro crashes the game), when the player enters a trigger
   volume, when a named flag is set, when the player jacks a titan (any, or from a group), or at level start.
3. Three event lists, each with **+ Enemy** (placed at the centre of the 3D view; move it with the gizmo) and
   **+ Action** (open/close/enable a gate or other state prop, start / stop a moving object (the level's moving
   models and props are listed), enemy AI on/off, music cue, announcement, message bar, wait, named flag, remove a
   group's enemies, restart an objective):
   - **On objective start** – runs once when it starts.
   - **During objective** – repeats while the objective is active: enemies here are an *infinite spawner*
     (next wave when the previous one is defeated, or every N seconds); stops when the objective finishes.
   - **On objective finish** – e.g. *Send message to object → OPEN* on an Uka Uka gate.
   - **Max attack power** (default 2000): how much the battle's enemies may attack at once. Too little and big
     titans keep their distance from Crash and never attack, even when he walks up to them. The game uses 100–500
     for its first Spike fights, 800–2000 for the bigger titans, 15000 for bosses. Battles saved with the editor's
     old default (200) are raised to 2000 when the project opens.
4. **Completes when**: *defeat X enemies from group Y* (0 = all) or *destroy X objects from a list* (state props
   reaching `broken`), after a time, or immediately. A ⚠ in the list marks one that can never finish (no enemy is in
   its group, or no objects are chosen).
5. Enemy **AI off** = stands on its spot and doesn't attack (what mojo rooms do with the titan you jack); an
   *Enemy AI on* action (needs the enemy's actor name) wakes it up.
6. **Show generated script steps** shows exactly what will be written. Export / Play / Export Mod include it.

**Music**: *Play music cue* has **▶ Play / ■ Stop** to listen to the cue (decoded with `tools/vgmstream`), and can use any chapter's music (**Music from** + **Cue**; the music file each cue plays is
shown, e.g. `cue_last_fight (crash_idea03b_boss_fight)` = the boss fight music). Music from another chapter is copied
into the level's own music set when you export, because a level only plays its own set. Tick *Interrupt* for battles
and add *Resume interrupted music* in On finish.

Boss music when jacked is not automatic: levels script it (`WAIT_Jack(boss group)` → `DO_StartMusic(…,
'cue_jack_boss')`). Make an objective *Starts: when the player jacks a titan from a group* → *Play music cue*,
tick *Repeat*. A level without that cue can borrow another level's music (e.g. `L4_E4_music` / `cue_jack_boss`);
the editor then loads that level's sound script too.
- **Sight radius** (in the *Spawn enemy* window): tick *This enemy has its own sight radius* to say how far this one enemy sees,
  like the game's levels do. It goes for Crash while he is inside that radius around the place where it spawned, whichever
  way it looks; once he is outside, it stops and walks back. Off: it sees as far as every enemy of its kind.
- A custom titan with a **behavior graph** has its graph's radiuses there instead, by their names. A value you change counts for
  this enemy only; the others follow the graph.

## Cutscenes (Gameplay → "Cutscenes")
A cutscene is a camera that flies through **shots** you place, with **events** at each shot. It needs the
Definitive Edition: the editor's runtime drives the camera, so Test Level uses it whenever a level has a cutscene.
- **New**: put the 3D view's camera where the first shot should be, press *New* and name it.
  - **+ Shot from view** adds the next shot where the view is, looking where it looks.
  - **Set to view** moves the selected shot there; **Look through** puts the view on a shot.
- **In the 3D view** every shot is an object under *Cutscenes*: a camera with an arrow the way it looks, joined
  to the next shot by a line. Move it with W and turn it with E (Rotation X = pitch, Y = yaw, in radians).
  Ctrl+D adds a shot after it, Delete removes it.
- **The camera's flight**: the shots are a guide. The camera flies one smooth curve through them without
  stopping. It eases in at the start, out at the end, and around a stay.
  - **Travel time**: how long the camera takes to get to the shot (the first shot: from the game's camera;
    0 = cut straight to it).
  - **Stay (s)**: how long the camera stays at the shot. The default 0 means it passes straight through.
- **Events at this shot** run in the order of the list (▲ ▼ to reorder). They start when the camera gets
  there and don't hold the camera: they keep running after it has flown on. The cutscene ends once the camera
  is through and every shot's events are done; the camera keeps the last view until then. The events:
  - **Trigger event**: starts a battle / objective. Its start becomes *When a cutscene triggers it*.
  - **Wait**: seconds; everything after it waits.
  - **Force disable battle**: turns the battle's waves off and clears its enemy groups (`DO_ClearSpawnGroup`).
  - **End level**: end music and the results screen.
  - **Steer titan**: pick an enemy that one of the level's battles spawns. It walks through its own points
    (green in the 3D view, joined by a green line; *+ Point* adds one where the view looks, Ctrl+D / Delete on a
    point too). Each point can have an attack (light / heavy / special), played by the titan's own fight tree.
    - A **ranged** attack gets a **target point** (red, with a red line from the titan's point): the shot flies
      there, up or down too. These are Eelectric's light attack, Parafox's light and special, Stinky's light and
      special, and Uka Uka's special.
    - **Battler** can't aim up or down: place his point so he faces where to shoot.
    - **Roller** can only do its special when steered (its light and heavy crash the game), so those aren't offered.
      A custom titan steers like the titan it was copied from.
    - Each attack holds the cutscene until the titan has finished it. Keep attacks away from Crash: a steered
      titan's attack can knock him out, which restarts the level from its checkpoint.
    - **Facing**: each point has a green arrow on the ground, the way the titan faces when it gets there. Turn the
      point with E (Rotation Y). Until you turn it, it faces the way it walked there. (The titan walks onto its
      point along the arrow, so it arrives facing that way.) While steered the titan ignores Crash, so it keeps that
      facing through its attacks instead of turning to him.
    - The cutscene waits until the titan has done all its points. A point it can't reach (blocked by a rock ...)
      is given up after a while (its walking distance plus 5 s), so the cutscene never hangs.
    - When the cutscene ends the titan fights again: once the camera is back on Crash (after the fade-in) it is
      made aware of him again, so it doesn't turn to him while the cutscene fades out. A titan spawned with
      *AI off* is held again. A titan blocked by something between it and Crash can look stuck (titans don't
      walk around obstacles well): give it a clear way.
    - The steered enemy gets an actor name if it has none (shown in the battle).
  - **Play SFX**: one of the game's sounds, at a volume. The events after it don't wait for it. Pick a sound
    group, then one of its sounds. The list holds what the level has loaded: its own sounds (ambience,
    voice lines, cutscene sounds), the menus' (*FE_SFX*: select, stingers, rewards ...), Crash's and the common
    character sounds, the pickups', and its characters' banks.
  - *Spawn VFX* is listed but not available yet.
- **Looks like the game's own cutscenes**: while it plays, the game's letterbox (black bars) is on and the
  HUD is hidden; both come back when it ends.
- **Delay (s)**: seconds the cutscene waits after its start (e.g. level start) before it plays; 0 = right away.
- **Fade in / out (s)** (default 1): the screen fades to black and back when the cutscene starts (it
  opens on the first shot) and when it ends (back on the player). 0 = no fade: the camera flies from the
  player's view to the first shot and blends back at the end.
- **Plays**: only when an objective's *Play cutscene* action plays it (that objective waits for the end
  unless you untick it), or at level start, after an objective, or when the player enters a trigger volume.
  *Player can't move while it plays* locks the controls.
- **▶ Preview in the view** flies the editor's camera through the shots with their travel times and waits.

## Titan Maker (Gameplay → "Titan Maker")

### Custom species in Definitive Edition

Choose **Create Tiny example** for a playable Tiny Tiger, or **Import custom GLB…** for a Blender model.
Save the workspace, place the new character through the Asset Browser or an objective, and test with
Definitive Edition. The level project and exported `.cott` include the rig and any imported WAVs.
The editor builds its own runtime copy in `Data/Working/de_runtime`. Launching the installed game normally
leaves this extension inactive.

For your own model, keep the Strong bone names and
Motion_Root, apply transforms, and export a binary glTF with one skinned triangle mesh, one material,
an embedded PNG and baked rotation/translation tracks. Use up to 65,535 vertices and 32 weighted bones.
Titan gameplay uses the **Fall** clip, not a jump.

- **Main Settings** holds the titan's main stats, what it blocks, its scale, its physics body, its hurtboxes and the stars over its head. The preview draws the body
  in blue, the hurtboxes in green and the picked part in yellow.
  - **Passive block** and **Guard block value** say which attacks bounce off. Every attack has a strength; the titan blocks attacks
    up to the number and is hit by stronger ones. The passive block counts all the time, the guard block value while it holds its
    guard up; both also count while Crash rides it. Some strengths: Crash's punches, spin and slide 2, his quick heavies 5, charged
    heavies 10; ordinary titans 20 to 30, big titans and bosses 60 to 90. The text under each box says what that number blocks.
    The game's Spike has 0 and 65. From a passive block of 10 on Crash can't stun the titan on foot, so he can't jack it.
  - **Titan scale** resizes the model, bones and clips; the imported model is kept, so 1 is always the original size. *Attacks,
    effects and mounts scale along* keeps hitboxes, effects, launch points, Move keys, the mask and Crash's seat in place on the
    titan. Damage, timing, ground trails / radiuses and the walk speed stay the same.
  - **Walk speed** is its top speed (stick all the way, or moving by itself); the game's Spike has 11.3. Below it says which clip
    plays then: slow titans use Walk, faster ones Run, at the pace that fits the speed and the titan's size.
  - **Physics body** is what walls, floors and characters bump into, **Hurtboxes** are where the titan can be hit. *Fit to the
    model* measures them from the mesh (new titans), *Spike's size* uses the game's Spike times the scale (titans made before
    this setting). The body can also have your own numbers; each hurtbox can be resized, moved or turned off.
  - **Stars over its head** has a size and an up / down position for the row that fills up *while it is hit* and for the ring
    *while stunned*. Both follow the height of the physics body by themselves; your settings come on top. The preview shows the
    stars you change; the check box switches between the two. The B button over a stunned titan keeps its place.
- **Actions** assigns movement, attacks, hit reactions, stun, death and recovery. Use View to play a clip.
  Drag the model to orbit and drag the timeline to inspect a pose. Rider offsets apply in game.
- **Combo** assigns one to three inputs, clips and damage volumes. West is X / Square and North is
  Y / Triangle. Tiny starts with three West swipes. The other button takes the heavy route when available.
- **Guard** picks Guard attack or Guard walk from its drop-down. **Guard attack** is Scorporilla's jab out of a block. Click Enable guard attack: while blocking with the
  titan, press West (X / Square) to hit back; the AI uses it after holding its block. Its timeline plays the
  model's own GuardAttack clip when it has one (else a copy of combo step 1) and stays grayed out (and unused in game) until enabled.
- **Guard walk** (Battler's walking block): check Enable guard walk, pick the loop clip (the model's GuardWalk
  when it has one) and the walk speed; while blocking, the stick walks and turns the titan.
- **Rolling special** (Rhinoroller): in the Specials tab add a Roll key. The titan rolls for as long as the key lasts,
  steered with the stick, and hits what is in its way; the AI uses it too. The model's Roll clip loops under it.
  A model without one gets a clip made from its Idle, curled up and turning. Put the rolling clip under it refits the clip.
- **Forced Roll** (Rhinoroller on the mask-grind slides): click Enable forced roll. While the jacked titan is on a slide floor
  it has to roll. The timeline takes VFX, Hitbox and Sound keys and repeats until the slide ends; a key over the
  whole timeline stays on for the whole roll. Pick the rolling clip and its speed above it.
- **Crash while rolling** (on the Roll key and in the Forced Roll tab, each with its own values): pick any
  of Crash's animations (type in the box to search) and what he is attached to. Not attached: he stays on top of the rolling
  body; Side, Height and Forward move him from there. Attached to a bone: Position is measured from that bone, and Turn with
  the bone decides whether he goes round with it or stays upright. Copy from Mounts takes the bone, position and rotation of
  his normal seat. Automatic goes back to the start.
- **Hitboxes** (what an attack hits) are Hitbox keys on the attack timelines: spheres on bones, drawn as orange rings.
- **Anti-Interrupt** keys (Combo, Heavy, Special and Guard attack timelines): while one lasts, no hit interrupts the titan, whether
  the AI or Crash controls it. Hits still take health. If its stars run out meanwhile, it is stunned once the key ends.
- **Tutorial** fills the native tutorial screen. Edit the titan, combo and special names and insert West
  and North into the instruction text. Open the tutorial with Back while riding. The game supplies the
  controller icons. Keep the text short enough for the native layout.
- **Behavior**: *Controlled by* chooses who drives the titan while nobody rides it.
  - **Behavior graph** (new titans): build what the titan does out of nodes. Drag from a node's right dot to another node's
    left dot to connect them; the lists *When*, *Do* and *Logic* (or a right-click) add nodes, Del removes, the
    wheel zooms, Ctrl+Z undoes. A click on a node shows its settings, and yellow text tells you what won't do anything in
    the game. *Start from…* gives you a ready graph to change.
    - **Radius**: signal while Crash is inside it (inverted: while he is not). It moves with the titan; *Fixed location* keeps
      it around the spot where the titan spawned, so Crash has to leave (or enter) that area, wherever the titan is.
      Give each one a **Name** (Sight, Attack range...): an enemy you spawn with an objective can have its own value for it.
    - **Walk**: walks to Crash (inverted: away from him) while it gets a signal, and at least for *Keep walking at least*.
    - **Return**: walks back to the spot where the titan spawned. A short signal is enough: it goes all the way, unless a
      newer signal for a **Walk** takes over. While its signal stays on, the titan goes back whenever something moves it.
    - **Attack**: one step of the titan's combo, the full combo (all its steps), heavy, special or guard attack. Sends a short
      signal once the attack has been performed, so attacks can be chained in any order. An attack that Crash interrupts
      sends none. *Rest afterwards* is its pause.
    - **Guard**: guards for the seconds you set, then sends a short signal. If its signal is still on, the guard stays up
      (*Rest afterwards* makes a pause). An attack whose signal comes during the guard ends it; one that was wanted before waits.
    - **Detect**: short signal when Crash does the chosen thing - guard, light, heavy, special (on a titan), spin, any attack,
      dodge or jump - on foot or on a titan he rides. Then it looks again after the seconds you set, so while he keeps
      guarding you get one signal every that many seconds.
    - **Damage taken**: short signal when Crash hurts the titan. An attack or guard wired to it comes after the stagger.
    - **Guard hit**: short signal when Crash hits the titan while it guards (with a Guard node).
    - **AND**, **OR**, **NOT**: all signals, any signal, no signal.
    - **Chance**: lets a signal through with a % chance. While the signal stays on it rolls again every so often.
    - Two things wanted at once: the signal that came last wins; equal attacks take turns. *AI off* on an objective's titan
      still keeps it still.
  - **Game AI: …** is what titans had before (native decision tree and its attack ranges); your older titans stay on it until
    you switch. Patrol also places a guard radius
  around objective and encounter spawns. Unkillable redirects stun timeout to recovery. It does not
  prevent every scripted death or level hazard.
- **Voices** assigns English game dialogue or a 16-bit PCM WAV of up to 30 seconds to individual actions.
  One voice plays at a time. A new line interrupts the previous line.
- **Effects** lets you drag from the Spike and Grizzly libraries or select an effect and click the
  destination button. Each swipe, heavy and special has its own list. Select a placed effect to adjust
  bone, local offset, start frame, scale and particle tint. Cyan rings mark the origin. Check particles
  in the game. Shared billboards and mesh textures keep their original colours.
- **Browse VFX** lists 280 of the game's effects: the titans', Crash's and Aku Aku's, the minions' and the shared
  impacts, smoke, debris and sparks. Swipe trails are marked "slash / swipe trail" (type `spike slash`). A new
  effect starts where the game's own attacks play it.

- **Projectile keys** (Combo, Heavy and Specials timelines) shoot a projectile. Select one to set:
  - **Custom launch point**: where the shot starts, in the titan's space (cyan sphere in the preview). Off = the
    game's spawn bone.
  - **Front (°)**: the cyan arrow - the shot's forward. X tilts it up / down, Y turns it left / right.
  - **Auto aim at the enemy**: flies at the titan's target. With **Gravity** on it is thrown on the arc that lands on
    the target at the shot's speed (**Arc**: High = a lob like Stinky's, Low = flatter; out of reach, 45°). Off (or
    no target): it flies along the arrow.
  - **Gravity** + **Gravity strength** (units/s², 20 by default), **Air drag** (slows it down over time).
  - **Speed** (units/s; *Game default* keeps the game's own launch speed, about 16).
  - **Shot delay**: the shot appears and hangs in place for that long, then flies (aiming as it is released).
  - **Strength**: what can stop the shot. A guard stops everything up to its own number: 65 for ordinary titans, 75 to 85 for
    the biggest ones, the *Guard block value* for yours. *Automatic* is 20, 40 with Stumble, 76 with Knockover or Launch. It
    doesn't change how the victim reacts.
  - **On hit** (Stun, Freeze, Poison) and **Knockback** (Stumble, Knockover, Launch with power, direction and up angle): the same
    as on a hitbox. A ridden titan isn't launched, it is knocked over and throws Crash off.
  A key with none of these set fires exactly like before (the game's own aimed shot). Hits, and stopping on the
  floor or a wall, stay the game's. Size is set per projectile, not per shot (**New projectile…** > **Size**): the
  game ignores scaling a flying projectile, so growing over time isn't possible.
- **Passive Effects**: visual effects that play all the time, like the frost on Ratcicle's claws: standing, walking, fighting,
  stunned and while Crash rides the titan. Add an effect, pick one of the game's effects (type to search) and the bone it hangs
  on; size, tint, position and rotation work as on VFX keys. **Copy to other side** puts it on the other hand or foot too.
  Effects made for one moment (slashes, flashes) start over each time they end. Up to 33 per titan. They change no attack, timing
  or sound. The preview shows them on every tab unless you uncheck that.
- **Tattoos**: how the titan looks once Crash has jacked it. **Save normal texture…**, paint the tattoos over it and load it as
  the **Jacked texture** (it replaces the whole texture). The **Glow mask** is black and white: white glows in and out like
  the game's tattoos, black stays lit; without a mask every change glows. The preview shows it on this tab (and on the
  others with the checkbox). In game a titan with tattoos has a 256-colour skin, like the game's own (up to 1024 px).

Each custom species gets a private subtype, model and attack records. They use the Strong movement,
timing and combat rules. Changing the special clip changes the animation of the stun roar.
Choosing a ranged AI does not add a projectile.

### Template copies

Make your own titan from an existing one. **New titan…** → pick the titan to copy (e.g. Battler) and a name. The
copy keeps the original's model, animations, moves and sounds; the original titan is never changed. It appears in
every enemy list (Objectives › + Enemy, Replace…) like any other titan.
- **Main stats**: health, block strength, attack power, damage multiplier, stamina (how many hits until stunned /
  jackable), special charge rate, sight distance, mojo dropped, projectiles per attack, and the **projectile** its
  special attack shoots (any `Weapons:Projectile:*`; it is loaded with the titan). **All stats** lists every value
  of the template (~125). Changed values are highlighted; setting one back to the original removes the change.
- **Textures**: **Dump textures** writes PNGs to `Data/TitanMaker/<titan>/`: the model textures (what you repaint),
  every skin variant (`skin_*.png`, including the jacked ones with the tattoo markings) and `tattoo_mask_*.png`
  (white = where the tattoos are). Paint over a model texture keeping its layout and use **Replace with image…**.
  Images are resized to a power of two if needed.
- **Skin & tattoos** (titans with a 256-colour skin: Battler, Spike, Grizzly, Scorporilla, Shellephant,
  Ratcicle, Stinky, Shurtle, Parafox, Roller, Eelectric, Yuktopus, Uka Uka, Nina's spider bot): three images -
  **Body** (normal look), **Tattoo shape** (white = marking) and **Tattoo glow** (colours while Crash controls the
  titan) - plus **Tattoo colour…** to recolour the glow in one click. Dump writes them as `SKIN_body.png`,
  `SKIN_tattoo_shape.png`, `SKIN_tattoo_glow.png`; paint and Replace. Previews show the normal and jacked look.
  Titans with colour variants have a **Start from skin** choice; it defaults to the first variant with tattoos
  (Battler: the purple `battler_normal_B` - its brown variant has no jacked skin). Sludge, Koala and Chiratta have
  no palette skin (only their textures can be repainted).
- **New projectile…** copies a projectile (Battler's tornado, Eelectric's bolt, Stinky's, Parafox's, Uka Uka's,
  Nina's rocket): damage, hit strength, explosion values, hit/explosion effect, and **Size** (×): a scaled copy of
  the projectile's look (particles, glow, mesh) and of the sphere it hits with, so a bigger shot also hits from
  farther out. Its physics size (what touches the ground) and its hit effect stay the game's. Titans with a launcher (Battler,
  Stinky, Parafox, Eelectric, Uka Uka, Nina's spider bot) can then shoot it (Projectile list); other titans have no
  projectile option. **Effect textures**: **Colour…** recolours the whole effect with a colour picker (each texture
  also has its own Colour…); plus the particle textures with preview, *Replace with image…*,
  *Back to original* and *Dump effect textures*; the custom projectile gets its own copy of the effect.
  **Hit effect** (the flash when it hits): same Colour… / texture options, on the custom projectile's own copy of the
  hit effect - the original projectile keeps the game's.
- Fight-script fixes that come with custom titans: a jacked custom titan gets its full (custom) health, and Battler's
  special fires "Projectiles per attack" shots (more than 3 fan out wider). The game's own titans are unchanged.
- Custom titans are saved in the project and in `.cott` mods, and appear in the **Asset Browser** (marked ★; category
  *★ Custom titans*) with their repainted look — double-click / right-click to place them, or *Edit in Titan Maker*.

## Custom levels (Level → New Custom Level…)
Turns your own 3D model into a new playable level (Definitive Edition runtime). A project can have several.
- **Model**: `.obj` (+ `.mtl` and its textures), `.gltf` or `.glb`, Y-up and right-handed (Blender's export
  defaults). 1 unit is about a metre (Crash is about 1.5 units tall); use **Scale** for other units.
  - Each material's colour texture (PNG, JPG…) is used, resized to a power of two (at most 1024).
  - A material without a texture uses its colour.
  - Lighting is baked into the vertices: a soft sun from above.
- **Collision**: everything in the model gets collision. Crash stands on floors and slopes and is stopped by walls.
  - The game allows at most 65,535 collision triangles per room, and its own rooms use under 8,000.
  - **Big models are split into rooms** automatically (up to 40,000 collision triangles each), the way the story
    levels are built. Every room stays loaded and drawn. Example: a 180,000-triangle map became 8 rooms; Crash
    stood on the floor in each of them.
  - Name a part (its object or its material) starting with `nocol` to draw it without collision: detail,
    grass, far scenery.
  - Start a name with `colonly` for collision that isn't drawn: a simple floor and walls under a detailed model.
  - Letter case doesn't matter (`NoCol_trees`, `colonly.floor`).
  - **Check model** shows how many triangles are drawn and how many get collision.
- **Meshes**: parts that share a material are joined into one mesh. Ripped levels come in thousands of small
  pieces, and the game stops drawing a room's meshes after a few hundred.
- **Level names**: the editor keeps the `Custom_<Name>` id within 18 characters. With a longer id the game shows
  "Invalid key: 0" instead of the title on the loading card; over 22 it crashes while loading. Older projects'
  longer ids are shortened when they open (their objects move along).
- **A new level**: each custom level gets its own entry in the game's level list (`Custom_<Name>`, after
  SoundTest), its own folder and room, and appears at the end of the editor's level list (tooltip: its name).
- **Start**: Crash starts on the floor in the middle of the model. The start is the level's start locator (it is
  also where he respawns until he reaches a checkpoint): select it and move it with W, or right-click the ground >
  *Set custom level start here*. Turn it with E (or its Rotation Y): the arrow shows the way Crash faces when the
  level loads. *Play test here* works as in any level.
- **Title**: *Title (in game)* is the big line of the card shown while the level loads, separate from the level's
  name (empty = the name); *Line above it* is the small line over it (default CUSTOM LEVEL; the story levels say
  EPISODE 1…). Both are written into the game's text in every language.
- **Lighting** (Custom Level Settings > Lighting): sun direction and height, sun colour and strength,
  ambient colour and strength, sun shadows (on/off, darkness) and shadow detail.
  - It is baked into the level's geometry when the level is built, as the game's own levels are. Characters take
    the colour of the ground they stand on.
  - Triangles are split where the light changes (shadow edges, light falloff), so shadows come out sharp without
    adding detail everywhere.
- **Light sources** (Add > Light, Ctrl+L, custom levels): a point light with colour, strength, range and
  shadows on/off in the panel. Move it like any object.
  - Update Lighting (F6) bakes the level again so the view shows the result. Export and Test Level always bake.
  - Lights also light the characters near them (Definitive Edition, the editor's runtime), through the game's own
    proximity lights, the ones Eelectric's shots use. The game uses at most 4 of them at a time: the first 4
    lights placed in the level.
- **Chapter select** (Definitive Edition, the editor's runtime): on the episode screen, **X** opens the same screen
  for the custom levels: LB / RB go through them (the LB / RB hints show only where there is a level that way),
  **X** or **B** goes back to the episodes, and **Y** (RANDOM LEVEL, only with two or more) starts another custom level. An X hint
  between EXIT GAME and RANDOM REPLAY says where X goes (CUSTOM LEVELS / STORY LEVELS). After a custom level the screen
  opens on that level, also after Test Level. Each shows its *Line
  above it* as the header, its *Chapter picture* (Custom Level Settings; any image, cut to a circle; none = episode
  1's) and two dolls: CRASH'S STATS and REPLAY CHAPTER (A starts the level). The replay doll is purple with green
  eyes (NOT COMPLETED) until the level is completed, then wood, bronze, silver or gold for the targets reached (kept in
  `<userdata>\cott_custom_levels.txt`, as the game's save only has room for 20 episodes). Every launch from the
  editor (Test Level, Launch Game) starts with the custom levels not completed; the mod launcher keeps them.
- **Results screen** (Minion Master / Spybots / Combo King): the targets are set in Custom Level Settings.
  - *Minion Master*: minions to defeat (Ratnicians, Koo-alas, Doom Monkeys…). While fighting, the game's minion
    counter shows the progress. 0 = no counter.
  - *Spybots*: spybots to destroy. A spybot is the prop *StateProps:global:sp_chamberBot* from the asset list:
    each one placed in a custom level counts when it breaks. *auto* = as many as are placed.
  - *Combo King*: the combo to reach (the story levels use 15-35).
  - Reaching a target shows the game's announcement, as in the story levels.
- **Music**: a copy of a chapter's music set (*Music from*, default L1_E1). Objectives can play its other cues.
  - **Songs**: your own music (*Add song…*: WAV, Ogg, MP3, FLAC, M4A…). Each song becomes a cue of the level's
    music (`cue_cott_<name>`) and loops like the game's tracks. Objectives can play it too (*Play music* → this
    level).
  - **Start music**: what plays when the level begins: nothing, a cue of the music set (default its
    `cue_start`), one of your songs, or any chapter's music (copied into the level).
  - Songs need the Definitive Edition. The game has no open encoder for its XMA audio, so the editor gives
    each song a stand-in stream, and the Definitive Edition plays the file itself in its place. WAV and Ogg
    are used as they are; other formats are converted to WAV once (with `tools/vgmstream`).
  - Mods (.cott) carry the songs' audio.
- **Sky** (Custom Level Settings):
  - *Sky from*: any level's own sky (all story levels, SoundTest, CombatArena01…; default SoundTest's stormy
    one).
  - *Sky image*: your own sky from a panorama image (2:1 equirectangular, e.g. 2048 × 1024, PNG/JPG…). It is
    put on a sphere around the camera, the image's middle facing the way the level starts; *Sky image turn*
    turns it. It replaces *Sky from*; *Clear* goes back to it. Mods carry the image.
- **More models**: *Add → Import Model…* (see below) adds more models to a custom level. They are built into
  its rooms when you play or export.
- **Objects**: everything the editor places works in custom levels: props and crates from the asset list, battles
  and objectives (Objectives / Battles panel), trigger volumes. Battles start after the level's *SpawnPlayer* step.
- **Checkpoints, pits and the end** (Add menu, placed at the centre of the view like trigger volumes; move and size
  them the same way):
  - **+ Checkpoint**: when Crash walks into the box, he respawns in its middle after dying. The level start is
    the first checkpoint. Without one he would respawn where he died.
  - **+ Death Zone**: Crash dies when he enters it. Put them under pits and below the level's edges.
  - **+ Level End**: walking into it completes the level: the end music, the game's results screen, then the
    episode menu.
- **Camera**: one camera zone over the whole level: from behind (−Z) and above. The Definitive Edition's free
  camera can still be used.
- **Testing**: **Test Level** / **Launch Game** build `Data/Working/de_game` (the game's archives rebuilt with the levels' new files) and
  starts the Definitive Edition on it with `--game`. The game files never change.
- **Sharing**: *Export Mod (.cott)* includes the custom levels (their built rooms, so players need no model files).
  In the mod launcher, **Start in** picks one of the enabled mods' custom levels (they are not in the episode
  select).
- The model is rebuilt whenever its file changes. Change its model, scale or music (or remove the level) with
  *Level → Custom Level Settings…* while it is open.

## Imported models (Add → Import Model…, Ctrl+M)
Places a 3D model in the open level, a story level or a custom level, at the centre of the view.
- **The dialog**: the model file (`.obj`, `.gltf`, `.glb`), its **Scale**, and **Collision** (on: Crash stands on
  it and is stopped by it). It shows the triangle counts and size.
- **In the editor** it is an object under *Models*, drawn with its textures:
  - move, turn and scale it with W / E / R or the Transform fields;
  - copy, paste, delete and undo work as for props;
  - the inspector has the Collision box.
- **When you play or export**, it is built into the level:
  - **custom level**: into its rooms, with the level's own model (more rooms if needed);
  - **story level**: into the room it stands in. Its look is added to the room, and its collision is added to
    the room's collision; the room's own triangles and surface materials stay as they are. A story room
    holds 65,535 collision triangles at most, so give big detailed models no collision, or `nocol` parts and
    a simple `colonly` part.
- The `nocol` / `colonly` part names work as in custom levels.
- *Export Mod (.cott)* includes the built models, so players need no model files.
- **Build as** (in the inspector): *Part of the level* (the default, described above) or *Prop*.
  - A **prop** is an object of its own in the game: a copy of the game's moving platform drawing and
    colliding with your model. It gets its own package and template on export (a new file, so the test build
    uses a rebuilt archive, like custom levels). It is turned and scaled as placed, and isn't lit by the custom
    level's baked lighting.
  - Props are listed under *Models › Imported props*.
- **Moving** (model props, and the game's props too): tick *Moves along a path*.
  - A game prop you placed (from the asset browser, or pasted) has the same *Moving* section.
  - A prop that was already in the level has **Make it move…**: it is swapped for a copy in the same place
    (the original is removed on export) that has the section. If the level's script uses that prop (a gate
    an objective opens ...), you're warned: the copy has a new name.
  - A moving game prop becomes a platform that draws the prop's model: it moves, but it no longer breaks,
    opens or gives pickups the way the original did.
  - It starts with two points: the model itself and one 4 units along X, joined by an orange line in the view
    with arrows showing the way it goes.
  - Each further point is an object under *Path points*. Select it in the view or the list, move it with W.
    *+ Add point* (or Ctrl+D on a point) adds one; Delete removes one. A path keeps at least two points.
  - The points move with the model when you move the model.
  - *Movement*: **Back and forth, again and again**, or **Once** (it stops at the last point).
  - *Starts*: **When the level starts**, or **On a message**: it stands still until an objective's action
    *Start / stop a moving object* sends *Start moving*. The same action's *Stop where it is* pauses it, and
    *Start moving* sets it going again.
  - *Pause at each point*: seconds it stops at every point.
  - There is no speed setting: the game moves every platform at its own pace. Tests found no setting that
    changes it.

## Crash of the Titans: Definitive Edition
The editor and the mod launcher only launch the fan-made Definitive Edition (CrashRecomp,
github.com/VitoMiguelF/crashott-pc), installed from your own copy of the game.
- **Editor**: Open **Test → Definitive Edition Settings** and select the installation folder. Both commands write your edits
  as a Definitive Edition mod (`Data/Export/de_mods/CotTEditor/rcf/<archive>/<file>`, an overlay: the game files
  never change) and start the game:
  - **Test → Launch Game** (Ctrl+F5): normally, from the title screen, to play through the menus and the episode
    select (**X** there opens the custom levels).
  - **▶ Test Level** (F5): **straight in the level you're editing**, intros and cutscenes skipped
  (option), with Crash teleported to the **test marker** anywhere in the level. Editor tests use their own
  userdata (`Data/Working/de_userdata`, a copy of your settings), never your saves.
- **Mod launcher**: Select the installed `CrashOTTDE.exe` or `CrashRecomp.exe`. The launcher reads the
  adjacent `game` folder, builds enabled mods into `ModLauncherData/de_mods` and starts the game with your own
  saves and settings.

## Testing with the 100% save
**Debug › Use 100% save file for tests** starts the game with a 100% save (all episodes unlocked), so you can test
any chapter: on the episode screen use LB/RB, select the doll next to Crash, press A and confirm **Yes**. The save
package (an Xbox 360 "CrashOTT GameSlot 1" file, chosen with *Choose 100% save file…*) is unpacked once; neither it
nor your normal test save is changed.
- **Definitive Edition**: the game then runs with its own user folder `Data/Working/de_userdata_100` (your settings
  copied in) holding the save as the runtime keeps saves (`content/B13EBABEBABEBABE/565507E4/00000001/CrashOTT
  GameSlot 1/`). With **Launch Game** it is slot 1 under Load Game.
## Mod launcher
Select the Definitive Edition executable next to the `game` folder containing `default.xex` and `default.rcf`.
The launcher can detect the editor's installation. Add `.cott` mods, tick the ones to use, order them
(later mods win conflicts) and press **Launch Game**. No separate ISO extraction is needed for the launcher.

Before it starts the game, the launcher checks whether the enabled mods can be loaded together. If they can't, the game isn't
started and the reasons are shown in red above the button:
- two mods have a different titan, projectile, custom level, objective, cutscene or named enemy with the same name;
- two mods hold different versions of the same objective or cutscene (two versions of one mod);
- a mod needs a titan none of the enabled mods has, or an object another mod removes;
- together they have more than 19 custom levels, or a level has more than 1024 *locators* (the game's own, plus one for every
  enemy you spawn). The game itself only has room for 256, and Episode 1 already uses 252, so a level with more starts with the
  editor's Definitive Edition runtime. The editor's log warns about this too;
- a mod's file is damaged, or the game can't be built with it.

The same thing in two mods is used once. Two mods that move or replace the same object still load: the later one wins and
the log says so.

`.cott` = zip with `mod.json` (name, author, description, version, target game) and `edits.json` (which objects
change and how), so several mods editing the same level combine instead of overwriting each other.

| | |
|---|---|
| Viewport | LMB select / orbit · MMB or Shift+LMB pan · wheel zoom · RMB + WASD/QE fly (Shift = fast) · F frame |
| Gizmo | W move (axis arrows; yellow centre = screen plane) · E rotate (Y, drag the centre) · R scale |
| Edit | Inspector number fields, Ctrl+Z / Ctrl+Y, Ctrl+S save |
| Test | **Right-click → Play test here** launches the level with Crash at that spot (one-off; the real spawn point is unchanged; far rooms are reached room by room, so Crash may hang in the air for a few seconds while the level streams in). Alt+click or **Set Test Start** (T) places a lasting start marker; **▶ Test Level** (F5) exports and starts the game in this level; **Test → Launch Game** (Ctrl+F5) exports and starts it normally (title screen, menus) |

## Data safety
```
Data/Original/  extracted files (read-only attribute; never written)
Data/Working/   project.json = your edits, editor_config.json
Data/Backups/   previous project.json versions
Data/Export/de_mods/  Definitive Edition test overlays
```
Edits are stored as a project and applied to copies of the original scripts on export. Only the changed
constants are touched; all other bytes stay identical.

No game files, extracted assets or decrypted executables are part of this repository.
