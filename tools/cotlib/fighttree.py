"""Fight trees (fighttrees/*.bfig): big-endian binary trees whose actions carry Lua source snippets, stored as
u32 length + text and compiled by the game at load. Some species values are hard-coded in those snippets instead of
read from the titan's template, which custom titans need to change:

  * on jack:      self.m_DamageableBehaviour:SetCurrentHitpoints( <species max> )   (Battler 100, Spike 30, ...)
  * Battler special: exactly three self:FireInDirection(...) calls, ignoring num_projectiles_number

The file holds sizes we don't know yet: a snippet whose length changes crashes the game at boot (verified
2026-10-08), while same-length edits load fine. So each statement is replaced by a short call to a helper function,
padded with spaces to the original length; the helpers (HELPERS, Lua source) are defined at load by the template
script (titans.add_lua_helpers). They read plain fields that a custom titan's template stores on the actor
(m_CottMaxHP, m_CottNumProj - see titans.tag_actor); the game's own titans don't have them and behave as before.
Reading a behaviour's template field (s.m_DamageableBehaviour.current_hitpoints_max_number) crashes the game.
"""
import re
import struct

HELPERS = r"""
CottData = {}
-- Sludge's native poison parameters, retaining the chosen hit reaction.
function CottPoison(s,volume,strength,damage,name,power,direction)
  s:AttackWithDOT(true,"Cott"..volume.."_AttackingShape",strength,damage,damage,name or "",power,direction,"Poison",2.0,5.0,1.0,5.0)
end
function CottEndPoison(s)
  s:AttackWithDOT(false)
end
-- Launch hitboxes: the attack name UkaLightAttack sends Strong / Projectile
-- victims into their native GetHitFlyAway. The attacker leaves its power,
-- direction and up angle here; CottFly (the victim's fly-away) reads them.
CottLaunchers = {}
function CottLaunch(s,volume,strength,damage,power,direction,p,a,u,dot)
  CottLaunchers[s.m_Actor] = { p = p, a = a, u = u }
  local shape = "Cott"..volume.."_AttackingShape"
  if dot == 1 then
    CottPoison(s,volume,strength,damage,"UkaLightAttack",power,direction)
  elseif direction == nil then
    s:Attack(true,shape,strength,damage,damage,"UkaLightAttack",power)
  else
    s:Attack(true,shape,strength,damage,damage,"UkaLightAttack",power,direction)
  end
end
function CottLauncher(d)
  local l = CottLaunchers[d]
  if l ~= nil then return l end
  local q = CActor.GetPosition(d)
  for k,v in pairs(CottLaunchers) do
    if ScriptObject.exists(k) then
      local r = CActor.GetPosition(k)
      if math.abs(r.x-q.x)+math.abs(r.y-q.y)+math.abs(r.z-q.z) < 0.01 then l = v end
      CottRelease(r)
    end
  end
  CottRelease(q)
  return l
end
function CottRelease(v)
  if CottReleaseFn == nil then CottReleaseFn = tovector().release end
  CottReleaseFn(v)
end
-- Anti-Interrupt keys: the runtime (cott/species.cpp) takes these two numbers, the game never sees them.
function CottArmor(s,on)
  local v = -1000002
  if on == 1 then v = -1000001 end
  s.m_DamageableBehaviour:SetBlockThreshold(v)
end
-- Same physics calls as the game's FlyAwayFromAttackingActor (damageable_methods):
-- flat direction away from the attacker plus y=1 (45 degrees) times the force.
function CottFly(s,f)
  local d = CDamageableBehaviour.GetDamager(s.m_DamageableBehaviour)
  local l = nil
  if d ~= nil and ScriptObject.exists(d) then
    if CottShotThrown ~= nil then l = CottShotThrown(s) end
    if l == nil then l = CottLauncher(d) end
  end
  if l == nil then
    s:FlyAwayFromAttackingActor(f)
    return
  end
  CottFlyTrace = l.p.." "..l.a.." "..l.u
  local p0 = CActor.GetPosition(d)
  local p1 = CActor.GetPosition(s.m_Actor)
  local x = p1.x-p0.x
  local z = p1.z-p0.z
  CottRelease(p0)
  CottRelease(p1)
  local m = math.sqrt(x*x+z*z)
  if m > 0 then
    x = x/m
    z = z/m
  end
  local a = math.rad(l.a)
  local c = math.cos(a)
  local n = math.sin(a)
  x, z = x*c+z*n, z*c-x*n
  local u = math.rad(l.u)
  local h = math.cos(u)*1.41421356
  g_PhysicsData:SetPhysicsType(EPhysicsType_STOP)
  g_PhysicsData:SetPhysicsVector({0,0,0})
  g_PhysicsData:SetPhysicsFactor(0)
  CActor.OnAction(s.m_Actor,g_PhysicsData)
  g_PhysicsData:SetPhysicsType(EPhysicsType_FORCE)
  g_PhysicsData:SetPhysicsVector({x*h,math.sin(u)*1.41421356,z*h})
  g_PhysicsData:SetPhysicsFactor(l.p)
  CActor.OnAction(s.m_Actor,g_PhysicsData)
end
function CottTag(a, b, hp, n)
  local d = { hp = hp, n = n }
  if a ~= nil then CottData[a] = d end
  if b ~= nil then CottData[b] = d end
end
function CottFind(s)
  local d = CottData[s]
  if d == nil and s.m_Actor ~= nil then d = CottData[s.m_Actor] end
  return d
end
function CottJackHP(s, v)
  local d = CottFind(s)
  if d ~= nil and d.hp ~= nil and d.hp > v then v = d.hp end
  s.m_DamageableBehaviour:SetCurrentHitpoints( v )
end
function CottFire(s, x, a1, a2, a3, a4, name, a6)
  s:FireInDirection( {x,0,-1}, s.m_Actor, a1, a2, a3, a4, name, a6 )
  local d = CottFind(s)
  local n = nil
  if d ~= nil then n = d.n end
  if n ~= nil and n > 3 then
    local k = 4
    local a = 0.4
    while k <= n do
      s:FireInDirection( {a,0,-1}, s.m_Actor, a1, a2, a3, a4, name, a6 )
      k = k + 1
      if k <= n then
        s:FireInDirection( {-a,0,-1}, s.m_Actor, a1, a2, a3, a4, name, a6 )
        k = k + 1
      end
      a = a + 0.2
    end
  end
end
"""


def _string_records(data):
    """[(start, end)] of u32-length-prefixed text records (start = length field)."""
    out = []
    for m in re.finditer(rb"[ -~\r\n\t]{12,}", data):
        # the low bytes of the length field can themselves look like text, so the record may start up to 3 bytes
        # into the printable run: accept the first start whose length field matches the run
        for s in range(m.start(), min(m.start() + 4, m.end())):
            p = s - 4
            if p < 0:
                continue
            n = struct.unpack_from(">I", data, p)[0]
            if 4 <= n <= m.end() - s and (s + n == m.end() or n >= m.end() - s - 3):
                if not out or p >= out[-1][1]:
                    out.append((p, s + n))
                break
    return out


def replace_snippets(data, fn):
    """Rewrite text records with fn(text) -> new text of the SAME length (or None to keep)."""
    out = bytearray(data)
    n = 0
    for a, b in _string_records(data):
        text = data[a + 4:b].decode("latin-1")
        new = fn(text)
        if new is None or new == text:
            continue
        if len(new) != len(text):
            raise ValueError("fight tree snippets must keep their length")
        out[a + 4:b] = new.encode("latin-1")
        n += 1
    return bytes(out), n


def _same_len(old, new):
    if len(new) > len(old):
        raise ValueError(f"replacement longer than original: {new!r}")
    return new + " " * (len(old) - len(new))


JACK_HP = re.compile(r"self\.m_DamageableBehaviour:SetCurrentHitpoints\( *([0-9.]+) *\)")


def patch_jack_hp(text):
    """In jack snippets: fill the titan to its template max HP when that is higher than the hard-coded value."""
    if "SetCurrentHitpoints" not in text or not ("EnableJackedEffects" in text or "ECharacterSkinType_JACKED" in text):
        return None
    return JACK_HP.sub(lambda m: _same_len(m.group(0), f"CottJackHP(self,{m.group(1)})"), text)


FIRE = re.compile(r"self:FireInDirection\( *\{ *(-0\.2) *, *0 *, *-1 *\} *, *self\.m_Actor *, *([^,]+?) *, *([^,]+?) *, *"
                  r"([^,]+?) *, *([^,]+?) *, *(\[\[BattlerSpecialAttack\]\]) *, *([^,)]+?) *\)")


def patch_battler_special(text):
    """Battler's last special-attack shot (the -0.2 one) also fires the extra shots up to num_projectiles_number."""
    if "BattlerSpecialAttack" not in text:
        return None
    return FIRE.sub(lambda m: _same_len(m.group(0), "CottFire(self,{},{},{},{},{},{},{})".format(*m.groups())), text)


FLY = re.compile(r"self:FlyAwayFromAttackingActor\( *([0-9.]+) *\)")


def patch_fly(text):
    """Victim fly-away (Strong / Projectile GetHitFlyAway*): CottFly applies a launch hitbox's direction and power,
    and falls back to the native call for every other attacker (Uka Uka, Nina, ...)."""
    if "FlyAwayFromAttackingActor" not in text:
        return None
    return FLY.sub(lambda m: _same_len(m.group(0), f"CottFly(self,{m.group(1)})"), text)


def patch_tree(data):
    """All custom-titan patches for one .bfig. Returns (new data, number of snippets changed)."""
    def fn(text):
        t = patch_jack_hp(text) or text
        t = patch_battler_special(t) or t
        t = patch_fly(t) or t
        return t
    return replace_snippets(data, fn)
