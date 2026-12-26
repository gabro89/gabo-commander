# Gabo Commander user guide

- [Installation](#installation)
- [The window](#the-window)
- [Selecting](#selecting)
- [Copying, moving, deleting](#copying-moving-deleting)
- [Viewing and editing](#viewing-and-editing)
- [Archives](#archives)
- [Multi-rename](#multi-rename)
- [Permissions and owner](#permissions-and-owner)
- [Phone and tablet](#phone-and-tablet)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Managing the service](#managing-the-service)
- [Settings](#settings)
- [Remote access](#remote-access)
- [Troubleshooting](#troubleshooting)

## Installation

You need a Linux server with systemd and Python 3.8 or newer. The installer adds `python3` and `git` if they are missing.

```bash
curl -fsSL https://raw.githubusercontent.com/gabro89/gabo-commander/main/install.sh | sudo bash
```

This installs the latest release. To install from a clone instead:

```bash
git clone https://github.com/gabro89/gabo-commander.git
sudo bash gabo-commander/install.sh
```

To see the wizard without installing anything, run `bash gabo-commander/install.sh --demo`. It asks every question, then only
lists what it would do. It needs neither root nor systemd, so it also runs in Git Bash on Windows.

### What the wizard asks

After choosing the language there are five steps. Enter accepts the default.

1. **User.** The program sees and changes files with this user's permissions. Your own user is the safe choice: it can only
   change its own files. With `root` it can manage the whole system, but a wrong delete can do more damage.
2. **Port.** 28090 by default. If it is taken, the wizard suggests a free one.
3. **Where it is reachable from.** The whole network, only this machine (behind a reverse proxy or an SSH tunnel), or one address.
4. **Password.** Recommended. Without one, anyone who can reach the port can use your files.
5. **Updates.** Whether to show a notice about new versions, and whether to install them automatically every night between 4 and 5 am.

You then get a summary, and nothing is set up until you accept it. If `ufw` or `firewalld` is active, the wizard also offers to
open the port. The program starts on every boot and restarts if it crashes.

### Installing without questions

```bash
sudo bash install.sh --yes --lang en --user alice --port 28090
```

This generates a password and prints it once at the end. The program only listens on 127.0.0.1; run `sudo gabo-commander config`
afterwards to open it to the network.

| Option | Meaning |
|---|---|
| `--yes` | no questions, use the defaults and the options below |
| `--lang en` | default language of the UI: `en`, `de`, `es`, `fr`, `it` or `hu`. The wizard itself is only in English and Hungarian |
| `--user NAME` | user to run as |
| `--port N` | port |
| `--host ADDR` | address to listen on. `0.0.0.0` opens it to the network |
| `--no-password` | with `--yes`: do not generate a password. Every user of the machine can then use the program |
| `--no-update-check` | never ask GitHub about new versions |
| `--auto-update` / `--no-auto-update` | install new versions every night, or not |
| `--demo` | only show what would happen |

### Steam Deck (SteamOS)

Switch to Desktop Mode and open Konsole. If you have never set a password for the `deck` user, do it first with `passwd`; `sudo`
needs it. Then run the same installer:

```bash
curl -fsSL https://raw.githubusercontent.com/gabro89/gabo-commander/main/install.sh | sudo bash
```

Run it as the user `deck`, reachable from the network, and set a password. The read-only system partition stays read-only.

Then open the address that the installer prints on your laptop or phone, on the same network. On the Deck itself, open
`http://localhost:28090/` in a browser. It also runs in Gaming Mode.

Useful folders (turn on hidden files with `Ctrl+H`, and save the ones you use often with **★**):

| Folder | Content |
|---|---|
| `~/.local/share/Steam/steamapps/common` | installed games, for mods |
| `~/.local/share/Steam/steamapps/compatdata/<app id>/pfx/drive_c` | the Windows drive of a Proton game; many saves are under `users/steamuser` |
| `/run/media` | SD card and USB disks |

Good to know:

- The management command is `~/.local/bin/gabo-commander`. Type it without `sudo`; it asks for the password by itself. If the
  shell does not find it, use `bash /opt/gabo-commander/gabo-commander.sh`.
- The installer adds its files in `/etc` to the list that SteamOS keeps during a system update
  (`/etc/atomic-update.conf.d/gabo-commander.conf`).
- The Deck is only reachable while it is awake. Before a long copy, plug it in and turn off automatic sleep in the power settings.
- The connection is plain HTTP. Use it on your home network, not on public Wi-Fi.
- Close a game before you change its files or saves. Steam Cloud can overwrite a save that you replaced.
- If the program is gone after a system update, run the installer again.

### macOS

The installer does not support macOS, because it sets up a systemd service. The program itself only needs Python 3.8 or newer, so you can
start it by hand from a clone: `GC_PASSWORD=secret python3 server.py`. This is not tested regularly. External disks have no icon
there; open `/Volumes` instead. Extended attributes, such as Finder tags, are not copied.

### What goes where

| Path | Content |
|---|---|
| `/opt/gabo-commander` | the program (a git clone) |
| `/etc/gabo-commander.env` | settings, readable only by root |
| `/var/lib/gabo-commander` | favorites and sign-ins |
| `/usr/local/bin/gabo-commander` | the management command (on SteamOS: `~/.local/bin/gabo-commander`) |
| `/var/log/gabo-commander-update.log` | log of the updates started from the UI |

## The window

![The main window](images/main.png)

From top to bottom: menu bar, toolbar, the two panels, and the F-key bar. The **active panel** has a blue header; commands work on
it, and copy and move go from it to the other one. Switch with `Tab` or a click.

Each panel has:

- **drive icons**: `/`, home, USB disks and network shares (NFS, SMB, sshfs), with free space below them
- **★** for favorite folders, **/** for the root, **~** for home, **..** for the parent folder
- **the path**: click it to type or paste another one
- **column headers**: click one to sort. *Modified*, *Created*, *Perms* and *Owner* can be hidden in the *View* menu

**Finding things.** Start typing to jump to a name. `Ctrl+F` filters the panel to names that contain the text or match a
pattern such as `*.jpg; *.png`; `Esc` turns it off. `Alt+←` and `Alt+→` go back and forward in the folder history.

**Favorites.** `Ctrl+D` lists them and *Add this folder* adds the current one. They are stored on the server, so every device
shows the same list.

**Folder sizes.** `Space` on a folder calculates its size. Sorting by size calculates all of them. `Alt+Shift+Enter`
refreshes them and only reads the folders that changed.

**Look and language.** Theme (automatic, light, dark), language (English, German, Spanish, French, Italian, Hungarian) and hidden files are in the *View* menu and
are remembered in the browser. So is *Lynx-style navigation*: with it, `→` enters a folder and `←` leaves it.

## Selecting

Selected items are red. If nothing is selected, commands work on the item under the cursor.

- `Space` or `Insert` selects the item under the cursor
- `Shift` with the arrow keys selects while moving
- `Ctrl`+click selects one item, `Shift`+click a range, the right button (also dragging) works like in Total Commander
- `Num +` and `Num −` select and unselect by pattern, `Num *` inverts
- `Ctrl+A` selects everything, `Esc` clears the selection

A plain click only moves the cursor and keeps the selection. If you prefer the Windows way, turn on
*View → Left click selects*.

## Copying, moving, deleting

`F5` copies and `F6` moves the selection to the other panel. You can also drag items to the other panel or onto a folder (this
copies; with `Shift` it moves), or use `Ctrl+C`, `Ctrl+X` and `Ctrl+V`.

The work runs on the server, in the background. You can go on working or close the page. The box in the corner shows the speed,
the time left and the expected finish time, and its ✕ cancels the task.

If something already exists at the target, you choose:

| Choice | What happens |
|---|---|
| Overwrite all | the existing files are replaced |
| If newer | only files that are newer than the existing one are copied |
| Skip | the existing files stay, the rest is copied |
| Rename | the copy gets a new name, such as `photo (2).jpg` |

`F8` or `Delete` deletes after a confirmation. **There is no recycle bin.**

**Upload:** drop files or folders from your computer onto a panel, or use *Files → Upload from computer*. Keep the page open until it
finishes.
**Download:** `Shift+F3`. A folder or several items arrive as one zip. If something could not be read, the zip contains an
`_errors.txt` that lists it.

## Viewing and editing

![Quick view in the dark theme](images/quick-view-dark.png)

- **Quick view** (`Ctrl+Q`): the other panel previews the item under the cursor: image, video, audio, text, PDF, or the contents of
  an archive.
- **View** (`F3`) opens the file in a new browser tab.
- **Edit** (`F4`) opens text files up to 5 MB. `Ctrl+S` saves, `Esc` closes. Files in UTF-8, Windows-1250 or Latin-1 are saved in the
  encoding they had. `Shift+F4` creates a new text file.

## Archives

`Enter` opens zip, tar, tar.gz, tar.xz and tar.bz2 files like folders. `Ctrl+PgDn` also opens other files that are really
zip or tar inside, such as `.jar` or `.docx`. Archives are read-only: view files with `F3` or quick view, and extract the selection with
`F5`, dragging, or `Ctrl+C` and `Ctrl+V`.

`Alt+F5` packs the selection to zip, tar.gz, tar.xz or tar. `Alt+F9` unpacks whole archives, each into its own folder if you want.
Items that would end up outside the target folder are refused. When packing to zip, a link to a file is stored as the file itself, but
a link that points outside the packed folder is left out and reported.

## Multi-rename

![Multi-rename](images/multi-rename.png)

Select the items and press `Ctrl+M`. Build the new names from a mask, and see the result in the list before anything happens. Problems
such as duplicate names are marked, and you can only start when there are none. *Edit names…* lets you edit the list by hand,
and *Undo* takes back the last renaming.

| Placeholder | Meaning | For `IMG_4021.jpg` in `Pictures/Alps` |
|---|---|---|
| `[N]` | name without extension | `IMG_4021` |
| `[N2-5]` | characters 2 to 5 | `MG_4` |
| `[N2,3]` | 3 characters from the 2nd | `MG_` |
| `[N5-]` | from the 5th to the end | `4021` |
| `[N-3-]` | the last 3 characters | `021` |
| `[E]` | extension | `jpg` |
| `[P]`, `[G]` | parent and grandparent folder | `Alps`, `Pictures` |
| `[C]` | counter, with the settings in the window | `1`, or `001` with 3 digits |
| `[C10+5:3]` | counter from 10, step 5, 3 digits | `010`, `015`… |
| `[d]`, `[t]` | modification date and time | `2026-08-14`, `06.31.00` |
| `[Y]` `[y]` `[M]` `[D]` `[h]` `[m]` `[s]` | parts of the date and time | `2026` `26` `08` `14` `06` `31` `00` |
| `[U]` `[L]` `[F]` `[n]` | from here on: UPPERCASE, lowercase, Each Word Capitalized, unchanged | |
| `[[]` `[]]` | square brackets | `[` `]` |

*Search for* takes several texts separated by `|`: searching `a|b` and replacing with `x|y` turns a into x and b into y. With
*Regular expression* on, use `$1`, `$2` for the groups.

## Permissions and owner

`F9` changes the permissions of the selection, with checkboxes or as a number, and the owner and group. Changing the owner usually needs
the program to run as root. Turn *Set permissions* off to change only the owner. A new owner or group clears the
setuid and setgid bits of files. Three digits (`755`) leave the setuid, setgid and
sticky bits alone, four digits (`2775`) set them too.

## Phone and tablet

<img src="images/phone.png" alt="The phone layout" width="300">

Narrow screens show one panel at a time; the **A** and **B** tabs switch between them. Tap a row to put the cursor on it, tap it again to
open it, and press and hold to select.

## Keyboard shortcuts

On a Mac, `Cmd` works in place of `Ctrl`.

**Moving around**

| Key | What it does |
|---|---|
| `↑` `↓` `PgUp` `PgDn` `Home` `End` | move the cursor (with `Shift`: select while moving) |
| `Enter`, double click | open the folder, archive or file |
| `Backspace`, `Ctrl+PgUp` | parent folder |
| `Ctrl+PgDn` | look inside any zip or tar based file |
| `Tab` | switch panels |
| letters | quick search by name |
| `Alt+←` / `Alt+→` | back / forward |
| `Ctrl+\` | root folder |
| `Alt+F1` / `Alt+F2` | drive menu of the left / right panel |
| `Ctrl+D` | favorite folders |
| `Ctrl+U` | swap the panels |
| `Ctrl+=` | open the same folder in the other panel |
| `←` / `→` | parent folder / enter folder, if Lynx-style navigation is on |

**Selecting**

| Key | What it does |
|---|---|
| `Space` | select, and calculate the size of a folder |
| `Insert` | select |
| `Ctrl+A` / `Esc` | select all / clear |
| `Num +` / `Num −` / `Num *` | select by pattern / unselect by pattern / invert |

**Files**

| Key | What it does |
|---|---|
| `F2`, `Shift+F6` | rename |
| `Ctrl+M` | multi-rename |
| `F3` / `Shift+F3` | view / download |
| `F4` / `Shift+F4` | edit / new text file |
| `F5` / `F6` | copy / move |
| `F7` | new folder |
| `F8`, `Delete` | delete |
| `F9` | permissions and owner |
| `Alt+F5` / `Alt+F9` | pack / unpack |
| `Ctrl+C` / `Ctrl+X` / `Ctrl+V` | copy / cut / paste |

**View**

| Key | What it does |
|---|---|
| `F1` | list of shortcuts |
| `F10` | menu bar |
| `Ctrl+Q` | quick view |
| `Ctrl+F` | filter |
| `Ctrl+H` | hidden files |
| `Ctrl+R` | refresh |
| `Alt+Shift+Enter` | refresh folder sizes |

Some browsers and desktops keep a few of these for themselves (often `Alt+F1` or `F10`). Everything is in the menus as well.

## Managing the service

| Command | What it does |
|---|---|
| `gabo-commander status` | is it running, version, address |
| `gabo-commander version` | installed version |
| `gabo-commander check` | is there a new version |
| `gabo-commander update` | install the latest release and restart |
| `gabo-commander config` | run the wizard again (user, port, password, updates) |
| `gabo-commander password` | set, change or turn off the password |
| `gabo-commander restart` (`start`, `stop`) | control the service |
| `gabo-commander logs` | follow the log |
| `gabo-commander uninstall` | remove it. It asks whether to delete the settings and favorites too |

Commands that need root ask for `sudo` by themselves.

### How updating works

`gabo-commander update` installs the latest release from GitHub, prints what changed and restarts the service. Your settings,
favorites and sign-ins stay.

With the update notice on, the server asks GitHub once a day for the newest version number. If there is one, a green **New version**
badge appears in the menu bar, and *Update now* runs the same command. The program does not get root rights for this: it leaves a
request file in `/var/lib/gabo-commander`, and a separate systemd unit runs the update. To check right away, use
*Help → Check for updates…*.

The log of the nightly automatic updates is in `sudo journalctl -u gabo-commander-autoupdate`.

## Settings

Use `sudo gabo-commander config` for everything the wizard asks about. The settings are in `/etc/gabo-commander.env`; after editing it by
hand, run `sudo gabo-commander restart`. The wizard and updates keep lines that they do not know.

| Setting | Meaning |
|---|---|
| `GC_HOST`, `GC_PORT` | address and port to listen on |
| `GC_LANG` | default language: `en`, `de`, `es`, `fr`, `it` or `hu` |
| `GC_PASSWORD_HASH` | the password as a PBKDF2 hash. Set it with `gabo-commander password` |
| `GC_UPDATE_CHECK` | `0` turns off the update notice and updating from the UI |
| `GC_ALLOWED_HOSTS` | names it may be opened under without a password, separated by commas |

When running `server.py` by hand, `python3 server.py --help` lists the options. Without a password it then only listens on 127.0.0.1,
unless you give `--host`.

## Remote access

Do not open the port directly to the internet: the connection is not encrypted. Better ways:

- **A VPN**, such as Tailscale or WireGuard. The simplest and the safest.
- **An SSH tunnel**: `ssh -L 28090:127.0.0.1:28090 alice@homeserver`, then open `http://localhost:28090/`.
- **A reverse proxy with HTTPS.** In the wizard choose *Only from this machine (127.0.0.1)* and set a password. With Caddy:

  ```
  commander.example.com {
      reverse_proxy localhost:28090
  }
  ```

You stay signed in for 30 days. After 8 wrong passwords the address is blocked for 15 minutes.

## Troubleshooting

**The page does not open.** Run `gabo-commander status`: it shows whether the program is running and at which address. If the address is
`127.0.0.1`, it only accepts connections from the server itself; change that with `sudo gabo-commander config`. If it runs but you
cannot reach it, check the firewall, for example
`sudo ufw allow from 192.168.0.0/16 to any port 28090 proto tcp`.

**The name is refused, but the IP address works.** Without a password it only answers on IP addresses and on the server's own name (for
example `homeserver`, `homeserver.local`, `homeserver.lan`), so that a malicious web page cannot reach it through your browser. Set a password, or add the name to
`GC_ALLOWED_HOSTS`.

**Permission denied.** The user the program runs as has no right to that file. Give that user access, or choose another user with
`sudo gabo-commander config`.

**Forgotten password.** Set a new one on the server with `sudo gabo-commander password`.

**Something else.** Look at `sudo gabo-commander logs`, and open an [issue](https://github.com/gabro89/gabo-commander/issues) with the
version and the relevant lines. Remove private file names first.
