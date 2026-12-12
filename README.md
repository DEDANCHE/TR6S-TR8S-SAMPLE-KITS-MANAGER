# TR-6S & TR-8S Sample & Kits Manager (`.t6k` / `.t8k`) — v0.2.0

A cross-platform (**macOS, Windows, Linux**) desktop application and CLI for creating, inspecting, editing, converting, and transferring sample kits for the **Roland TR-8S** and **TR-6S** Rhythm Performers.

![Roland TR-8S & TR-6S Sample & Kits Manager GUI Screenshot](docs/gui_screenshot.png)

---

## Key Features

* **TR-8S and TR-6S workstation:** Square pad controls show sample status and hardware values. Switch between the 11-pad TR-8S and 6-pad TR-6S layouts.
* **Sample library and preview:** Scan configured folders, filter and search samples or kits, and load samples onto the selected pad. Selecting a sample plays it and shows its waveform. Click **Preview** to replay it.
* **Audio import:** WAV, AIFF/AIF, FLAC, MP3, OGG/Vorbis, Opus, M4A/AAC and WMA files are decoded and normalized to the hardware-compatible 44.1 kHz PCM16 format. 24-bit/32-bit WAV and 48/96 kHz sources are supported through import and are resampled to 44.1 kHz. Compressed formats use `soundfile` when available or `ffmpeg` as fallback.
* **Library indexing:** Choose one folder from any accessible drive. Selecting a new folder replaces the previous library root and only that folder is indexed; old folders are discarded and are never rescanned. **Refresh** rescans the selected folder and adds only newly discovered files. The library shows discovery, indexing progress, and a final count. Hover over the indexing status for the current path or a list of inaccessible paths.
* **Waveform and DSP editing:** View and audition a sample waveform, adjust trim markers, and use the controls directly below the waveform for mono, normalize, fit-to-block, reverse, pitch, fades, HPF/LPF, and gain. Horizontal sliders mirror the numeric controls; A/B previews are non-destructive, with an explicit **Apply DSP** action when the edit is ready.
* **Kit management:** Create, open, save, and convert `.t8k`/`.t6k` kits. Export kits to SD-card folders or ZIP archives, and create or restore SD-card backups with the CLI.
* **Pattern files:** Open, edit, save, inspect, convert, and export `.t8p`/`.t6p` patterns. The desktop editor provides A–H variations and a 1–32-step grid matching the file format.
* **USB MIDI SysEx:** Inspect MIDI ports, run a kit transfer preflight, send a kit to a hardware slot, and cancel a transfer.
* **CLI tools:** Build and convert kits, extract embedded samples, generate kits from a sample library, inspect and convert patterns, and manage SD-card exports/backups.
* **Downloads:** [GitHub Releases](https://github.com/DEDANCHE/TR6S-TR8S-SAMPLE-KITS-MANAGER/releases) provides Windows and Linux x64 packages and macOS disk images for Apple silicon and Intel. You can also build locally using the platform scripts below.

---

## Installation (Windows, macOS, Linux)

| Platform | Standalone Application | Native Installer / Package | Local One-Click Build Script |
| :--- | :--- | :--- | :--- |
| **Windows (x64)** | `dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe` | `dist\TR6S-TR8S-Sample-Kits-Manager-Setup-Windows-x64.exe` | `build_windows.bat` |
| **macOS** | `dist/TR6S-TR8S-Sample-Kits-Manager.app` | `dist/TR6S-TR8S-Sample-Kits-Manager-macOS.dmg` | `bash build_macos.sh --install` |
| **Linux (x64)** | `dist/TR6S-TR8S-Sample-Kits-Manager-Linux-x64` | `dist/tr6s-tr8s-sample-kits-manager_0.2.0_amd64.deb` | `bash build_linux.sh --install` |

### Option A: Windows Standalone `.exe` & Setup Installer (Easiest on Windows)
* **One-Click Launch:** Double-click **`dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe`** to launch the graphical desktop app without opening a terminal window.
* **Windows Setup Wizard (`Setup.exe`):** Run **`dist\TR6S-TR8S-Sample-Kits-Manager-Setup-Windows-x64.exe`** to:
  * Install the application to `%LOCALAPPDATA%\Programs\TR6S-TR8S-Sample-Kits-Manager` (or `C:\Program Files\...`)
  * Create **Desktop** and **Windows Start Menu** shortcuts with the custom Roland TR icon
  * Register **`.t8k` (TR-8S)** and **`.t6k` (TR-6S)** file associations in Windows Explorer so double-clicking any `.t8k` or `.t6k` file opens it directly in the editor
  * *(To remove shortcuts and file associations, uninstall through Windows Settings.)*
* **Drag-and-Drop Support:** Drag any `.t8k` kit, `.t6k` kit, one or multiple `.wav`/`.aiff`/`.flac` samples, or a sample pack folder directly onto `dist\TR6S-TR8S-Sample-Kits-Manager-Windows-x64.exe` (or its Desktop shortcut) to open and smart-map onto the drum pads immediately.
* **Rebuild Windows Package Locally:** Install [Inno Setup 6](https://jrsoftware.org/isinfo.php), then use this PowerShell prompt from the repository root:
  ```powershell
  python -m pip install --upgrade pip
  python -m pip install ".[build]"
  python packaging\generate_icon.py
  .\build_windows.bat
  ```
  The Windows build installs NumPy, SciPy, PySide6, and PyInstaller, regenerates the icons, creates the standalone `.exe` with PyInstaller, and compiles the Windows installer when Inno Setup is available. USB MIDI uses the built-in native WinMM transport on Windows; macOS/Linux use `python-rtmidi`.

### Option B: macOS Standalone `.app` Bundle & `.dmg` Disk Image
* **Drag-and-Drop DMG Installer:** Open **`dist/TR6S-TR8S-Sample-Kits-Manager-macOS.dmg`** and drag **`TR6S-TR8S-Sample-Kits-Manager.app`** into `/Applications`.
* **Finder & Dock Integration:** Includes Retina `.icns` icons (`tr_manager/assets/tr_manager.icns`), `Info.plist` document types, and macOS Apple Events (`::tk::mac::OpenDocument`) so double-clicking any `.t8k` or `.t6k` file in Finder or dropping a kit/sample onto the Dock icon opens it directly.
* **Build & Install Locally on macOS:**
  ```bash
  bash build_macos.sh --install
  ```

### Option C: Linux Standalone Binary, `.deb` Package & Desktop Installer
* **Debian / Ubuntu / Mint / Pop!_OS (`.deb` Package):**
  ```bash
  sudo apt install ./dist/tr6s-tr8s-sample-kits-manager_0.2.0_amd64.deb
  ```
* **Universal Linux Desktop Installer (Fedora, Arch, openSUSE, Ubuntu — no `sudo` needed):**
  ```bash
  bash build_linux.sh --install
  ```
  Installs the executable to `~/.local/bin/tr-sample-manager`, application launcher to `~/.local/share/applications/tr-sample-manager.desktop`, icon to `~/.local/share/icons/`, and XDG MIME associations (`application/x-roland-t8k` & `application/x-roland-t6k`) so `.t8k` and `.t6k` files open on double-click.

### Option D: Python Source Install (macOS, Windows, Linux)
* **Python 3.10 or later**
* The GUI requires PySide6, NumPy, and SciPy. USB MIDI uses `python-rtmidi` on macOS/Linux and the native WinMM transport on Windows. `soundfile` is optional and recommended for FLAC/MP3 support.

```bash
git clone https://github.com/DEDANCHE/TR6S-TR8S-SAMPLE-KITS-MANAGER.git
cd TR6S-TR8S-SAMPLE-KITS-MANAGER
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**Launch the desktop interface:**
```bash
python -m tr_manager
```

You can also launch it explicitly with `python -m tr_manager gui`.

To build standalone executables, install the optional build dependencies first:

```bash
python -m pip install ".[build]"
```

---

## Usage

### 1. Launch Desktop GUI
```bash
python -m tr_manager
```
* **Pad preview:** Click a loaded pad to play its sample. The TR-6S uses keys `1`–`6`, and the TR-8S uses `1`–`0` and `-`.
* **Switch Machine (`TR-8S` / `TR-6S`):** Select the target machine in the top bar. The current kit and pattern are converted to the corresponding 11-pad or 6-pad layout without clearing loaded samples that map to shared pads.
* **Drag and Drop:** Drop one or more audio files, a sample folder, or a kit/pattern file onto the main window. Audio files are smart-assigned to compatible pads.

### 2. Command-Line Interface (CLI)

* **Build a `.t8k` (TR-8S) or `.t6k` (TR-6S) kit from a folder of samples:**
  ```bash
  # Build a TR-8S (.t8k) kit
  python -m tr_manager build --machine TR-8S --name "909 RAVE" --folder ./my_samples --output ./909_RAVE.t8k --mono --fit-1block

  # Build a TR-6S (.t6k) kit
  python -m tr_manager build --machine TR-6S --name "ACID 6S" --folder ./my_samples --output ./ACID_6S.t6k --mono
  ```

* **Inspect an existing `.t8k` or `.t6k` file:**
  ```bash
  python -m tr_manager info ./909_RAVE.t8k
  ```

* **Convert between `.t8k` (TR-8S) and `.t6k` (TR-6S):**
  ```bash
  python -m tr_manager convert ./909_RAVE.t8k --machine TR-6S --output ./909_RAVE.t6k
  ```

* **Inspect, convert, or export a pattern:**
  ```bash
  python -m tr_manager pattern-info ./ACID_138.t8p
  python -m tr_manager pattern-convert ./ACID_138.t8p --machine TR-6S --output ./ACID_138.t6p
  python -m tr_manager pattern-sd-export ./ACID_138.t8p /Volumes/TR8S_SD
  ```

* **Extract embedded `.wav` samples from a `.t8k` or `.t6k` file:**
  ```bash
  python -m tr_manager extract ./909_RAVE.t8k --output ./extracted_wavs
  ```

* **Export a kit directly to an SD card directory:**
  ```bash
  python -m tr_manager sd-export ./909_RAVE.t8k /Volumes/TR8S_SD --export-wavs
  ```

* **1-Click SD Card Full Backup & Restore:**
  ```bash
  # Create a timestamped backup of your SD card (kits, WAVs, patterns, settings)
  python -m tr_manager sd-backup /Volumes/TR8S_SD --output-dir ./Backups --machine TR-8S

  # Restore a backup archive onto an SD card
  python -m tr_manager sd-restore ./Backups/TR8S_SD_Backup_20261105.zip /Volumes/TR8S_SD --machine TR-8S
  ```

* **⚡ Smart Kit Generator (Auto-assemble balanced kits by genre):**
  ```bash
  # Auto-assemble an 808 Trap kit for TR-8S
  python -m tr_manager smart-kit --genre "808 Trap / Hip-Hop" --machine TR-8S --output ./TRAP_808.t8k

  # Auto-assemble a Lo-Fi kit from a folder of samples for TR-6S
  python -m tr_manager smart-kit --genre "Lo-Fi / Chillhop" --machine TR-6S --folder ./my_samples --output ./LOFI_CHILL.t6k
  ```

* **Send a kit directly to TR-8S or TR-6S over USB MIDI:**
  ```bash
  python -m tr_manager usb-ports
  python -m tr_manager usb-send ./909_RAVE.t8k --slot 12
  python -m tr_manager usb-send ./909_RAVE.t8k --slot 12 --dry-run --json
  ```

* **Machine-readable CLI output:**
  ```bash
  python -m tr_manager info ./909_RAVE.t8k --json
  python -m tr_manager usb-ports --json
  python -m tr_manager pattern-info ./ACID_138.t8p --json
  ```

---

## Running Tests

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## GUI Architecture

The desktop window in `tr_manager/gui_qt.py` is the application orchestrator. Its
behavior is split into focused mixins so presentation, document actions, and
hardware operations can evolve independently:

* `gui_theme.py` owns palettes and stylesheet generation.
* `gui_workstation.py` composes kit, sample editor, library, and pad view mixins.
* `gui_pattern.py` composes pattern rendering and controller mixins.
* `gui_usb.py` owns connection, preflight, transfer, and progress behavior.
* `gui_app.py` owns window-level keyboard, settings, drag/drop, and diagnostics.

See [docs/FORMAT_SPEC.md](docs/FORMAT_SPEC.md) for the complete byte-level specification of the `.t8k` / `.t6k` container format and USB MIDI SysEx protocol.

---

## Disclaimer & License

Licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE).
*Roland, TR-8S, TR-6S, and AIRA are trademarks of Roland Corporation. This project is an independent community tool and is not affiliated with or endorsed by Roland Corporation.*
