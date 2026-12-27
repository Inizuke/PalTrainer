# Palworld Trainer: source code and build steps

The trainer is plain Python. It has no compiled code of its own. `PalTrainer_1.0.zip` contains:

| Folder in the ZIP | Content | Source |
|---|---|---|
| `PalTrainer/programm` | the trainer: Python files and four data files (JSON) | this repository |
| `PalTrainer/python` | an unmodified, reduced copy of Python 3.13.14 with NumPy 2.5.3, Pillow 11.3.0 and Pymem 1.14.0 | python.org and pypi.org |
| `PalTrainer/start.bat` | starts `python\pythonw.exe starter.py` | this repository |

All `.exe`, `.dll` and `.pyd` files in the ZIP belong to the second row. They are bundled so that players do not have to install Python.

## What the trainer does on a PC

- It reads and writes the memory of the running Palworld process, and it runs code inside that process to call functions of the game. That is how a trainer works, and it can trigger heuristic virus scanners.
- It only works in the player's own single-player world and turns itself off when other players are present.
- The trainer has no network code. The only download is in `start.bat`: if the folder `python` is missing, it installs NumPy, Pillow and Pymem with `pip`. The release contains that folder, so this does not happen there.
- It changes no game files. It writes its settings and world backups to its own folder, or to `%LOCALAPPDATA%\PalTrainer` if that folder is write-protected.

## Build it yourself

You need Windows and Python 3.13 with pip. Run this in PowerShell in the root of this repository. `msiexec /a` only unpacks the files, it installs nothing.

```powershell
$b = "$PWD\build"
New-Item -ItemType Directory -Force "$b\msi", "$b\wheels" | Out-Null

# 1. Official Python, signed by the Python Software Foundation
foreach ($n in 'core', 'exe', 'lib', 'tcltk') {
    Invoke-WebRequest "https://www.python.org/ftp/python/3.13.14/amd64/$n.msi" -OutFile "$b\msi\$n.msi" -UseBasicParsing
    Start-Process msiexec -ArgumentList '/a', "`"$b\msi\$n.msi`"", '/qn', "TARGETDIR=`"$b\parts`"" -Wait
}

# 2. Official libraries from PyPI
python -m pip download numpy==2.5.3 pillow==11.3.0 pymem==1.14.0 --no-deps --only-binary=:all: --python-version 313 --platform win_amd64 -d "$b\wheels"

# 3. Put the bundled Python together, then pack the ZIP
python werkzeug\laufzeit_bauen.py "$b\parts" "$b\wheels" werkzeug\laufzeit\python
python werkzeug\packen.py "$b"

# 4. Compare your build with the published file
python werkzeug\compare.py PATH\TO\THE\DOWNLOADED\PalTrainer_1.0.zip "$b\PalTrainer_1.0.zip"
```

Step 4 should report `0 different`. The SHA-256 of the two ZIP files differs, because a ZIP stores the time of each file. The files inside are the same.

SHA-256 of the published `PalTrainer_1.0.zip`:
`35dfb0d23ddda2dd768ee6275856cb9857be3f6b35a372085a1415f3e4ab4d45`
