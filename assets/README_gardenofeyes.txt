Map For Goblins - DLL Edition v%VERSION%
For The Garden of Eyes overhaul.
Loot & world-map icons generated from The Garden of Eyes' own game data.
No regulation.bin changes. Pure DLL - no gfx or other extra files.
Unofficial: not affiliated with The Garden of Eyes author - please
don't report issues with this add-on to them.

This package contains just two files:
  MapForGoblins.dll   - the mod
  MapForGoblins.ini   - settings (all icon categories ON by default;
                        edit to turn ones off)

IMPORTANT: this build matches The Garden of Eyes version it was
generated from (see the mod page). After a The Garden of Eyes update,
markers can be slightly off until this mod is updated too.

============================================================
Install (into an existing The Garden of Eyes install)
============================================================
Load MapForGoblins.dll as a native DLL with the same loader you use for
The Garden of Eyes (next to TheGardenOfEyes.dll).
- me3: copy MapForGoblins.dll and MapForGoblins.ini next to your .me3
  profile, open the profile in a text editor and add a new section:
      [[natives]]
      path = 'MapForGoblins.dll'
- ModEngine2: copy both files next to config_eldenring.toml and add
  "MapForGoblins.dll" to the external_dlls list under [modengine].
Then launch the game the way you launch The Garden of Eyes.

============================================================
Updating from an older version
============================================================
Replace MapForGoblins.dll with this one (keep your MapForGoblins.ini -
new options are added automatically).

============================================================
Settings & notes
============================================================
- All icon categories are ON by default. Edit MapForGoblins.ini to turn
  off the ones you don't want. The mod creates the file if missing and
  auto-adds any new options on launch, so it stays current across updates.
- In-game mod menu: press F10 (or Y+R3 on a controller) to open a
  settings panel and toggle icon categories. Category toggles take effect
  right away on the open map; some options apply on the next map open.
- Markers come from The Garden of Eyes' map data merged over the base
  game, so loot the mod didn't change is covered too.
- Questions and bug reports: https://discord.gg/JvTMwPCygB
