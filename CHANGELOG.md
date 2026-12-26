# Changelog

<!-- Write new changes under "Unreleased"; release.sh turns it into the version heading. -->

## Unreleased

## 1.8.0 – 2026-12-26

- The installer supports SteamOS (Steam Deck) without turning off the read-only system partition. See the user guide.
- The installer and `gabo-commander status` also show the IP address on systems without `hostname -I`, such as Arch.

## 1.7.0 – 2026-12-26

- New languages: German, Spanish, French and Italian (*View* menu, or `--lang` / `GC_LANG` for the default). The install wizard stays
  in English and Hungarian.

## 1.6.1 – 2026-12-26

- Copy, move, pack, download as zip and unpack stay in the folders they started in, even if another local user replaces one of
  these folders, or a folder above the files, with a link while they run.
- Without a password, a web page open in the same browser can no longer make the server calculate folder sizes, build a zip or
  read an archive. Your own scripts that call the API without a password must send the header `X-GC: 1`.
- Unpacking a tar again sets the permissions and dates of the right folders if the archive replaces a link that led to them.
- The viewer, the editor and the download refuse device files and named pipes: opening one could block forever or have side effects.

## 1.6.0 – 2026-12-26

Security (found by an audit of the whole code):

- An unattended install (`--yes`) generates a password and prints it (`--no-password` turns this off): without one, every user of
  the machine could reach the files. Existing installations keep their settings; set a password with `sudo gabo-commander password`.
- Starting `server.py` by hand without a password only listens on 127.0.0.1, unless `--host` or `GC_HOST` is given.
- Without a password only IP addresses and the server's own name are accepted, not every local-looking name.
  Other names: `GC_ALLOWED_HOSTS`.
- Unpacking `...zip` no longer goes to the parent of the chosen folder. A crafted tar can no longer change permissions outside
  the target, or leave links there that point outside it.
- Packing or downloading a folder as zip leaves out links that point outside the folder, and reports them.
- Files being copied, unpacked or saved can only be read by their owner until they get their final permissions.
- Copy, move, delete and permission changes no longer follow links that another local user swaps in while they run. A folder is not
  copied into a link of another user.
- Changing the owner no longer puts the setuid and setgid bits back.
- The editor refuses to save if the file was replaced by a link since it was opened.
- The one-line installer no longer uses files from the current folder.
- Unpacking stops before the disk is full. The number of connections is limited, in total and for each address.
- `server.py --password` no longer leaves the password in the process list.
- Requests without sign-in no longer use memory for their body; the login limit counts an IPv6 /64 network as one address.

Other:

- The installer no longer reports the port as in use right after the service was stopped.
- The texts of the UI and of the server are in one file for each language; see `docs/TRANSLATING.md`.

## 1.5.15 – 2026-12-26

- Documentation: new README with screenshots, a user guide (`docs/USER-GUIDE.md`) and a security policy.
- The server code is split into modules (`gabo/`); nothing changes in how it works. Start it with `server.py` as before.

## 1.5.14 – 2026-12-26

- A file name that is not valid UTF-8 (e.g. from an old Latin-2 system) no longer makes the whole folder impossible to open;
  such files can be viewed, copied, renamed and deleted.
- Copying or moving as root also keeps the owner of folders, not only of files.
- Permissions (F9): changing only the owner or group no longer rewrites the permissions (new *Set permissions* checkbox).
  A four-digit mode (e.g. `1777`, `2775`) now also sets the setuid, setgid and sticky bits; three digits leave them alone.
- Downloading a folder as zip: folders that cannot be read are listed in `_errors.txt` instead of silently missing.
- A small tar that contains a zip is no longer mistaken for a zip.
- A slow refresh or folder change no longer throws the panel back to an earlier folder.
- Many connections opened at the same moment are no longer refused.
- With the page open in two tabs, answering the "already exists" question in one closes it in the other; cancelling the
  outdated question no longer stops the running copy.
- Copying as root keeps the setuid and setgid bits of files; they are dropped if the owner cannot be kept.
- Behind an HTTPS proxy the session cookie is marked `Secure` (you need to sign in once more).
- `gabo-commander uninstall` also removes the favorites and sessions when you choose to delete everything.
- The one-line installer installs the latest release, not unreleased commits.

## 1.5.13 – 2026-12-26

Security:

- Unpacking a crafted tar (symlinks built on each other) could write outside the target folder. Archive items are now
  also refused if their folder leads out of the target through a symlink that was already there.
- An unattended install (`--yes`) without a password only listens on 127.0.0.1, unless `--host` is given.
  Existing installations keep their settings.
- Without a password the server only answers on IP addresses and local names (protection against DNS rebinding).
  Other names: `GC_ALLOWED_HOSTS` in `/etc/gabo-commander.env`.
- `gabo-commander update` (and the automatic update) installs the latest release, not unreleased commits.
- The limit on wrong passwords can no longer be bypassed with parallel requests.
- Requests with a negative length, or a GET with a body, are handled safely.

Data loss:

- Saving in the editor on a full disk no longer empties the file.
- Unpacking: a damaged item no longer destroys the existing file or stops the rest.
- Packing to tar: if a file shrinks meanwhile (e.g. a log), the items after it are no longer lost.
- The ✕ button of the editor also asks before dropping unsaved changes.
- Delete, copy, rename etc. always work in the folder where they were started, even if the panel changes folder meanwhile.
- Your own `name.gcpart` file is no longer overwritten when copying `name`.
- Editor: characters of old encodings are kept; if a character cannot be saved in the file's encoding, you get an error
  instead of a silent `?`.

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
