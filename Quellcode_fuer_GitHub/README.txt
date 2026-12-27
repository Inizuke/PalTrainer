PALWORLD TRAINER
================
Deutsch: siehe LIESMICH.txt

For single-player. The trainer only changes the running game in memory, never the game files.


GETTING STARTED
---------------
1. Extract the whole ZIP (right-click > "Extract All"), for example to Documents\PalTrainer.
2. Start Palworld and load your own world.
3. Double-click start.bat.
4. F12 shows and hides the trainer. The button at the top right closes it and turns everything off.
5. GUIDE.txt explains in short how everything works.

There is nothing to install, Python is included in the "python" folder.
The order doesn't matter: the trainer waits until the game is running and a world is loaded.

Language: the trainer speaks English and German. Switch under Overview > "Language / Sprache", it applies right away.
Names of Pals, items and places come from the game and appear in the language you play Palworld in.


IF SOMETHING DOESN'T WORK
-------------------------
"Windows protected your PC"
    This shows up for anything freshly downloaded from the internet. Click "More info" > "Run anyway".
Your antivirus complains
    Trainers read and write the memory of another program, which looks suspicious to antivirus software.
    The whole trainer is readable Python code in the "programm" folder, so you can check what it does.
"Palworld is running as administrator"
    Start Palworld without administrator rights, or right-click start.bat and choose "Run as administrator".
The trainer is not visible
    Press F12 in the game. In exclusive fullscreen the game covers everything: switch the game to borderless window.
"Not single-player / not the host"
    The trainer only works in your own world, not on servers and not in other players' worlds.


AFTER A PALWORLD UPDATE
-----------------------
The trainer finds its memory locations by itself at every start, so it should survive most updates.
If something no longer fits, it only turns off the affected features and shows what is missing.
You can save a report under Overview > Diagnostics. It contains no names and no paths from your PC.


GOOD TO KNOW
------------
- The trainer remembers what is on and turns it back on at the next start, except Flying, Free camera, World speed,
  games and shows. To stop that: Overview > "Save automatically".
- These stay without the trainer: level, points, effigies, items, your own Pals, buildings, base level and base size.
- Back up your world before bigger experiments: copy %LOCALAPPDATA%\Pal\Saved\SaveGames.
- Before the trainer deletes a caught Pal for the first time, it backs up your world to "programm\backups" by itself.
- New version of the trainer: just extract it over the old folder. Your settings and blueprints are kept.
- To remove it: close the trainer and delete the folder. If it is in a write-protected folder, also %LOCALAPPDATA%\PalTrainer.

Tested with the Steam version on Windows 11. The Microsoft Store / Game Pass version is detected,
but has not been tried yet.
