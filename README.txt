EZPROP | QUICK START FOR WINDOWS

EZProp turns recordings into clips you can review and save. It runs on
your PC. The browser is just the interface.

1. Extract the EZProp ZIP into a regular folder, if you downloaded a ZIP.
2. In that folder, double-click Start EzProp.cmd. Approve one-time setup
   if prompted. It installs only missing essentials.
3. In the browser, choose Home > Try a sample, or Add video to use an
   MP4 you have permission to edit. No account or API key is required.
4. Follow the job in Processing queue. Review the clips in Needs review,
   then save the ones you approve from Approved.

IF EZPROP DOESN'T OPEN

- If EZProp is already running, starting it again opens that copy.
- If another app is using port 5000, you'll see:
  Error: Port full find another
- Select Find another port. EZProp tries 5001 through 5005 in order.
  If all five are in use, enter a free port number from 1024 to 65535.
  EZProp opens and remembers the chosen port. It won't stop another app.
- If no browser tab opens, copy the address shown by Start EzProp.

UPDATES AND YOUR FILES

The official GitHub source ZIP includes the public key. Leave it beside
Start EzProp.cmd. The extracted copy checks for newer signed releases at
startup. You can also go to Settings > EZProp updates > Check for updates.
If no signed update is available or you're offline, EZProp opens as usual.
If you cloned with Git, use git pull instead. See docs/setup.md.

Keep your local data folder and settings. Closing a browser tab does not
stop EZProp. Optional 14-day Trash cleanup is off by default.

WHERE TO READ MORE

README.md       Features, basic use, and optional Buffer drafts
docs/patch-notes.txt   What's changed in this source update
In Create Video, Auto-preview updates after edits; turn it off to render manually.
docs/setup.md   Setup, troubleshooting, and manual download links
docs/notices.md Third-party licenses and media reuse guidance

A local MP4 is the easiest way to start. EZProp setup does not install the
optional JavaScript tools needed by some YouTube links, or the optional
tools for neural narration, advanced ranking, or speaker colors.


Private research (optional)

Go to Settings > Connect Cloudflare (also in Discover > Research Library).
Enter the Worker URL and reader key from your operator. A contributor key is
optional; sending stays off unless you opt in. Your findings stay on this
device. Connected devices see the approved total and approved aggregate comparison counts. No media, transcripts,
or research results belong in GitHub.


Updating from GitHub main

This is a source-code update. There is no new beta, tag, release, or signed
updater download. Keep your existing settings and data.


On a device already set up by the research operator, **Connect Cloudflare** checks the connection in one click without asking for a key. Choose **Manual setup** on a new device. Neither action enables uploads.


Discover and timeline update (December 9, 2026)
Discover adds the Library of Congress Folklife feed and eight browse-only video archives. Open the original video on its source site; a catalog listing does not grant download or reuse rights. In Create video, use Previous/Next Scene or the bracket keys ([ and ]) to jump between scenes.

NVIDIA speaker colors: If the verified WSL runtime is configured, CPU is the default. In Settings > General, run Check GPU compatibility before turning on GPU mode. Audio stays on your PC.
