# EZProp startup updates

A normal Start EzProp launch checks TrueArya/EZProp GitHub Releases **only** if
a publisher key verified out of band is saved beside the launcher as
ezprop-release-public.xml. Core setup commands, Git worktrees,
and already-running app instances skip the updater. The launcher does not
download or trust a key supplied in the same release it is verifying.

To publish a release, use a trusted, separately stored RSA signing key of at
least 2048 bits. Provide these three assets at the release: ezprop-update.json,
ezprop-update.sig, ezprop-app-update.zip. The JSON has an increasing positive
integer sequence, GitHub release tag, ZIP size in bytes, SHA-256 of the ZIP,
and runtime_sha256 equal to the SHA-256 of requirements/windows-lock.txt.
The signature is the binary RSA PKCS#1 v1.5 SHA-256 signature of the exact JSON
bytes. The signing key never belongs in the repo, bundles, or a shared folder.

The ZIP contains the full signed inventory of managed app source, assets and
documentation, with paths relative to the app root. Do not include private
data, the signing key, updater, launch/bootstrap files, or dependency
manifests. Include src/app.py, src/server.py and README.md. A build that needs
a different dependency lock uses manual setup instead of changing packages
under a working installation.

The core-only setup changes setup and removes the optional toolkit launcher.
Use the new source ZIP or update the Git checkout to get those bootstrap changes.
An app-only signed update will not replace an older launcher or remove installed tools.

The updater verifies the signature, downloads the exact versioned ZIP, checks
its hash and file names, stages and compiles Python files, then replaces
app-managed files. It removes absent files only if it previously installed
them and their contents are unchanged. Untracked files and local edits are
not deleted. Projects, settings, backups, research, Windows packages,
Python installations, and shared toolkits are never uninstalled. If the new
build cannot start, EZProp restores and starts the prior build when safe.


An update to GitHub main alone does not trigger auto-update. Only the
separately signed release assets above are checked. For this repository-only
update, use the manual instructions in [Setup](setup.md).
