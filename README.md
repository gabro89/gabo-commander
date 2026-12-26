# Gabo Commander

A two-panel, Total Commander-style file manager that runs in the browser and manages the files of a Linux server.

![Two panels side by side, three selected items being copied to a USB disk with speed and time left](docs/images/main.png)

- **Nothing to install besides Python 3.8+**: it uses only the standard library. No pip, no npm, no database.
- **Works like the classic**: F-keys, Tab between panels, Insert and Num + to select, quick search by typing.
- **Set up in a minute**: a wizard installs it as a systemd service, and one command (or one click) updates it.
- **On a Steam Deck too**: manage its games, mods, saves and SD card [from your laptop or phone](docs/USER-GUIDE.md#steam-deck-steamos).
- **On your phone too**, in light or dark, in English, German, Spanish, French, Italian or Hungarian.

[Install](#install) · [Features](#features) · [Keyboard shortcuts](#keyboard-shortcuts) · [Update](#update) ·
[Security](#security) · **[User guide](docs/USER-GUIDE.md)**

## Install

On any Linux with systemd (Ubuntu, Debian, Raspberry Pi OS, Fedora, Arch, [SteamOS](docs/USER-GUIDE.md#steam-deck-steamos)…):

```bash
curl -fsSL https://raw.githubusercontent.com/gabro89/gabo-commander/main/install.sh | sudo bash
```

The wizard asks which user to run as, the port (default **28090**), where it should be reachable from, a password, and how
to handle updates. Press Enter to accept a default. It shows a summary before it sets up the service:

```
╭─ Summary ─────────────────────────────────────╮
│ Version                1.5.14                 │
│ Folder                 /opt/gabo-commander    │
│ User                   alice                  │
│ Port                   28090                  │
│ Address                0.0.0.0                │
│ Language               en                     │
│ Password               yes                    │
│ Update notice          on                     │
│ Automatic update       off                    │
╰───────────────────────────────────────────────╯
```

Then open `http://SERVER_IP:28090/` in the browser.

Other ways to start:

| | |
|---|---|
| Look at the wizard without changing anything | `bash install.sh --demo` from a clone (also in Git Bash on Windows) |
| Install without questions | `sudo bash install.sh --yes --lang en --user alice --port 28090` (prints a generated password) |
| Run it without installing | `GC_PASSWORD=secret python3 server.py` from a clone |

Every question and option is explained in the [user guide](docs/USER-GUIDE.md#installation). On macOS there is no installer,
but you can [start it by hand](docs/USER-GUIDE.md#macos).

## Features

**Files**
- Copy, move and delete in the background, with speed, time left and estimated finish time
- If the target exists: overwrite, skip, rename, or overwrite only if the source is newer
- Drag and drop between the panels; drop files or folders from your computer to upload them
- Download a folder or several items as one zip, built on the fly
- Change permissions and owner (chmod, chown)

**Viewing and editing**
- Quick view of images, video, audio, text and PDF in the other panel
- Built-in text editor that keeps the file's encoding
- Zip and tar archives open like folders; pack to zip, tar.gz, tar.xz or tar

**Finding your way**
- Drives, USB disks and network shares as icons, with free space
- Favorite folders, stored on the server, so they are the same on every device
- Filter by text or pattern, folder history, folder sizes, sorting, optional columns

**Multi-rename**, with name masks, counter, dates, search and replace, regular expressions, live preview and undo

| Quick view, dark theme | Multi-rename |
|---|---|
| ![Dark theme, the right panel previews the picture under the cursor](docs/images/quick-view-dark.png) | ![Multi-rename window with a name mask and a preview of the new names](docs/images/multi-rename.png) |

On a phone it shows one panel at a time, with A/B tabs:

<img src="docs/images/phone.png" alt="One panel on a phone screen with A and B tabs at the top" width="300">

## Keyboard shortcuts

The most used ones. **F1** shows the list in the app, and the [user guide](docs/USER-GUIDE.md#keyboard-shortcuts) has all of them.

| Key | What it does |
|---|---|
| `Tab` | switch between the panels |
| `Enter` / `Backspace` | open / parent folder |
| `Space` / `Insert` | select (`Space` also calculates the size of a folder) |
| `Num +` / `Num −` / `Num *` | select by pattern / unselect by pattern / invert |
| letters | quick search by name |
| `F2` / `Ctrl+M` | rename / multi-rename |
| `F3` / `Shift+F3` | view / download |
| `F4` / `Shift+F4` | edit / new text file |
| `F5` / `F6` | copy / move to the other panel |
| `F7` / `F8` | new folder / delete |
| `F9` | permissions and owner |
| `Alt+F5` / `Alt+F9` | pack / unpack |
| `Ctrl+Q` / `Ctrl+F` / `Ctrl+D` | quick view / filter / favorite folders |

## Update

```bash
sudo gabo-commander update
```

This installs the latest release and restarts the service with your settings. When a new version is out, a green
**New version** badge also appears in the menu bar, and you can update from there with one click. If you turn on automatic
updates in the wizard, the server does it by itself at night.

The same command does the rest: `gabo-commander status`, `config` (the wizard again), `password`, `logs`, `restart`,
`uninstall`. See [Managing the service](docs/USER-GUIDE.md#managing-the-service).

## Security

- It can do whatever the user it runs as can do. Run it as your own user, not as root, unless you need root.
- **Set a password**, even on a home network. It is stored as a hash, and repeated wrong passwords are blocked for 15 minutes.
- **Do not open the port to the internet.** Use a VPN such as Tailscale or WireGuard, or a
  [reverse proxy with HTTPS](docs/USER-GUIDE.md#remote-access).

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Development

| File | What it is |
|---|---|
| `server.py` | the program to start: reads the options and starts the server |
| `gabo/web.py` | HTTP server and API |
| `gabo/listing.py` | folder listing, drives, folder sizes |
| `gabo/jobs.py` | background jobs (copy, move, delete), permissions, multi-rename |
| `gabo/archives.py` | zip and tar: pack, unpack, browse |
| `gabo/auth.py` | password, sessions, saved state |
| `gabo/update.py` | update check and updating from the UI |
| `gabo/common.py` | settings, errors |
| `gabo/lang/` | messages of the server, one file for each language ([how to translate](docs/TRANSLATING.md)) |
| `static/` | the UI (HTML, JS, CSS) without frameworks; texts in `static/lang-*.js` |
| `install.sh` | setup wizard |
| `gabo-commander.sh` | the `gabo-commander` command |
| `tests/` | server tests: `python3 -m unittest discover tests` |
| `release.sh` | releases a new version |

To release: note the changes under `## Unreleased` in `CHANGELOG.md`, then run `./release.sh` (`minor`, `major` or an exact
version also work, `--dry-run` previews). It updates the version, commits, tags and pushes; GitHub Actions creates the release
page. Servers notice the new version within a day.

## License

[MIT](LICENSE). Gabo Commander is an independent project, not affiliated with Total Commander or its author.
