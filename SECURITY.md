# Security policy

## Supported versions

Only the [latest release](https://github.com/gabro89/gabo-commander/releases/latest) gets security fixes.
Update with `sudo gabo-commander update`.

## Reporting a vulnerability

Please do not open a public issue. Report it privately on GitHub:
[**Report a vulnerability**](https://github.com/gabro89/gabo-commander/security/advisories/new)
(repository → *Security* → *Report a vulnerability*).

Include the version (`gabo-commander version`), how to reproduce the problem, and what an attacker could do with it.

## What counts

Anyone who is signed in can read, change and delete everything the service's user can. That is what the program is for, so
it is not a vulnerability by itself. These are:

- getting in, or reaching files, without the password
- a web page or a file (an archive, a file name, a previewed document) that makes the program do something its user did not ask for
- getting more rights on the server than the service's user has, for example through the updater
