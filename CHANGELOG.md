# Changelog

<!-- Write new changes under "Unreleased"; release.sh turns it into the version heading. -->

## Unreleased

## 1.5.12 – 2026-11-30

- Delete and conflict dialogs: a long name without spaces (e.g. `Movie.2024.2160p.BluRay-GROUP`) wraps at dots and
  dashes instead of overflowing, so clicking it no longer shows a scrollbar.

## 1.5.11 – 2026-11-30

- The folder size progress bar is now below the folder name, at full width, so it no longer jumps as names change.

## 1.5.10 – 2026-11-30

- Folder sizes are kept on the server (in memory only, about 30 MB at most), so they survive deleting, copying,
  page reloads and going back and forth: after a file operation only the affected folder and its parents are
  recalculated. The list shows the known sizes right away.
- *Refresh folder sizes* (toolbar button, Alt+Shift+Enter) reads again only the folders that changed since the last time.
  A file that grew in place (e.g. a log) does not change its folder, so for that use *Mark → Recalculate folder sizes fully*.
  *Mark → Clear folder size cache* frees the memory. F3 on a folder refreshes that one.
- The refresh button (Ctrl+R) also checks the folder sizes already known in the panel (only changed folders are read).
  Automatic refreshes (returning to the window, end of a file operation) don't, so they stay quick.
- A folder size older than an hour is checked again by itself when the folder is listed.
- Progress bar under the list while folder sizes are calculated (✕ stops it).

## 1.5.9 – 2026-11-30

- Sort by size now calculates the missing folder sizes by itself (also in every folder you enter while sorted by size),
  and folders move to their place as the sizes come in. Fixed: the remembered sizes from 1.5.8 were not restored
  after leaving a folder.

## 1.5.8 – 2026-11-30

- Sort by size: calculated folder sizes are remembered per folder, so after entering a folder and coming back the
  order stays the same and the cursor lands where it was. A finished copy/move/delete forgets them.

## 1.5.7 – 2026-11-12

- New folder (F7): the name under the cursor is offered (selected, so you can just type over it; for a file without
  the extension). If an item with that name is already here, the dialog says so and stays open.

## 1.5.6 – 2026-11-12

- Installer demo: `bash install.sh --demo` walks through the wizard without changing anything (also in Git Bash on Windows).
  The summary table no longer shifts at accented words.
- The server checks GitHub for a new version once a day instead of every hour (*Help → Check for updates…* still checks right away).
- The browser asks about updates only when you open the page or log in, not every hour.
- Installer: new look (header, step indicator, framed summary and address) and an optional **automatic update**
  every night between 4 and 5 am (`sudo gabo-commander config` to turn it on).

## 1.5.5 – 2026-11-12

- New: the Modified, Created, Perms and Owner columns can be shown or hidden in the *View* menu.

## 1.5.4 – 2026-11-12

- Left click only moves the cursor and keeps the selection, like in Total Commander (select with the right button, Ctrl+click,
  Shift+click). The old behavior: *View → Left click selects (Windows style)*.

## 1.5.3 – 2026-11-11

- An unreachable network drive (NFS, SMB) no longer blocks the drive bar or ties up the server: it waits at most 1.5 s and shows the last known size.
- Background tabs ask the server less often.
- Code cleanup: duplicated code merged (dark theme CSS, file type detection, dialogs, patterns).

## 1.5.2 – 2026-11-11

- Moving a file onto its own hardlink removes just the source name, and the target keeps the content. Copying onto it has nothing to do.
  Deleting one hardlink still leaves the other one intact.

## 1.5.1 – 2026-11-11

- Fix: going up from a folder no longer jumps to the top of the list; the cursor stays visible on the folder you left.
- Fix: right-button drag selection no longer skips rows when the mouse moves fast, and scrolls the list at its edges.
- Fix: moving or overwriting a file onto itself through another path (symlinked folder, hardlink) could empty and delete it.
- Overwriting while copying and saving in the editor go through a temporary file: a full disk or a cancel no longer leaves a broken file.
- Fix: renaming that only changes upper/lower case works on USB, SMB and exFAT drives too.
- Stuck connections (e.g. a paused video in quick view) are closed after 2 minutes, so they don't keep deleted files open.

## 1.5.0 – 2026-11-11

- Update from the UI: *Update now* in the new-version dialog. The app gets no root rights: a systemd unit runs `gabo-commander update`.
  Available after one more `sudo gabo-commander update`.

## 1.4.0 – 2026-11-11

- Lynx-style navigation, can be turned on in the *View* menu: → enters the folder or archive, ← goes to the parent folder.

## 1.3.1 – 2026-11-11

- The new-version notice shows up within an hour of a release (it used to take up to 6 hours), and *Check for updates* always asks GitHub fresh.

## 1.3.0 – 2026-11-11

- Multi-rename (Ctrl+M) like in Total Commander: mask, counter, date, search and replace (regex too), case, preview, undo.
- Look inside archives (zip, tar.gz, tar.xz, tar.bz2) like folders: Enter / Ctrl+PgDn, F3, quick view, F5 extracts the selection.

## 1.2.0 – 2026-11-10

- Download folders and multiple items as one zip (Shift+F3).
- Pack / unpack: zip, tar.gz, tar.xz, tar.bz2 (Alt+F5 / Alt+F9).
- Filter in the panel (Ctrl+F).
- Favorite folders, stored on the server (Ctrl+D).
- Quick view of images, video, audio, text and PDF in the other panel (Ctrl+Q).
- Dark theme (automatic, light, dark).
- Phone layout: one panel with A/B tabs, bigger rows, tap / long-press.
- Sign-ins survive restarts and updates; too many wrong passwords block the address for 15 minutes.

## 1.1.1 – 2026-11-10

- MIT license.
- `release.sh`: one command to release a version (VERSION, CHANGELOG, commit, tag, push).
- Every version tag gets a GitHub Release page with its changelog.

## 1.1.0 – 2026-11-10

- English UI next to Hungarian; switch under *View → English / Magyar*. Server messages are translated too.
- Setup wizard (`install.sh`), also as a one-liner: `curl … | sudo bash`.
- `gabo-commander` management command: `update`, `status`, `check`, `config`, `password`, `logs`, `uninstall`.
- Version number in the UI, plus a notice when a new version is out on GitHub.
- Default port: 28090.
- Password stored as a PBKDF2 hash.

## 1.0.0

- First version (not published).
