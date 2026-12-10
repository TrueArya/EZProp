# EZProp setup and usage

Turn a recording into ranked, captioned clips with EZProp.

## Before running

- Use 64-bit Windows. Extract the downloaded ZIP, or clone the repository if you use Git.
- Double-click **Start EzProp.cmd**. The first run may ask to install missing tools: Python 3.12, FFmpeg/FFprobe, the Microsoft C++ runtime, Python packages, and the local speech model (up to 141 MiB).
- No separate EZProp installer, account, or API key is required for basic clipping. Start with the built-in sample or an MP4 you have permission to edit.

## If the port is busy

If EZProp is already running, double-clicking **Start EzProp.cmd** opens that copy.

If another app is using port 5000, the launcher shows **Error: Port full find another**:

1. Click **Find another port**. EZProp tries 5001 to 5005 in order.
2. If all five are busy, type a free port number from **1024 to 65535** and click **Use this port**.
3. EZProp opens your browser and remembers the chosen port. It doesn't close another app. Choose **Cancel** to leave everything as-is.

If the browser doesn't open, copy the address shown by the launcher. Closing a browser tab does not stop EZProp.

## Updating without losing your files

- **Official source ZIP:** Leave the included public key beside **Start EzProp.cmd**. The extracted copy checks for newer signed GitHub Releases at startup. You can also use **Settings → EZProp updates → Check for updates**; it won't restart while jobs are queued or running.
- **Git checkout:** Finish your jobs, close EZProp, and run `git pull` from the project folder.
- Back up and keep `data/`, `.env`, and `.streamlit/secrets.toml`. A fresh copy can reuse prepared tools from `%LOCALAPPDATA%\EZProp-Toolkits`, but doesn't automatically bring over your local projects.

If Auto speaker tracking cannot download its face model, regular clips use **Fit full source**. This preserves the full picture but does not identify speaker changes.

Source changes on GitHub main are not signed updater packages. If you use the ZIP, get the new source files from GitHub and follow the backup guidance above.

## If setup fails

If a download fails, rerun Start. If the prepared speech model fails checksum verification, close EZProp, rename the `whisper-base-v1` folder inside `%LOCALAPPDATA%\EZProp-Toolkits\models` to keep it as a backup, then rerun Start. Never disable Windows security to run a dependency.

<details>
<summary>Manual dependency setup and official download links</summary>

| What | Where to get it | Why it is needed |
| --- | --- | --- |
| Python 3.12 (64-bit) | [Python for Windows](https://www.python.org/downloads/windows/) · [Python 3.12 release with Windows installers](https://www.python.org/downloads/release/python-31210/) | Runs EZProp. Enable **Add Python to PATH** during setup if offered. |
| FFmpeg and FFprobe | [FFmpeg downloads](https://ffmpeg.org/download.html) → Windows builds | Cuts, captions, and exports video. Choose a build with **libx264** and **libass**, then add its `bin` folder to PATH. |
| Microsoft Visual C++ Redistributable (x64) | [Microsoft downloads](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) | Windows runtime for local transcription. Install it if it is not already present. |

**One-time setup (no EZProp installer):** On the GitHub repository, select **Code → Download ZIP**, extract it, and open PowerShell in the project folder (the one with **Start EzProp.cmd**). Then run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements/requirements.txt
```

Run **Start EzProp.cmd** to prepare the pinned local speech model. If you choose automatic speaker framing, EZProp may fetch the small, checksum-verified Face Landmarker model from Google on first use. That is part of its core framing feature and does not install a separate toolkit.

</details>

## Not included in Windows setup

EZProp does not bundle or install NVIDIA speaker colors, Kokoro narration, Ollama/Qwen, or Deno/Node. Tools and settings already on your PC are left alone. Some existing configurations can still use previously installed tools, but they are outside the core setup. See [third-party notices](notices.md) for licensing background.

## Instructions

1. Open **Start EzProp.cmd**. For a desktop icon, create a shortcut to it instead of moving the file.

   <details>
   <summary>Start manually from PowerShell</summary>

   Run this from the EZProp folder once your local Python environment is set up. Open the matching localhost address and keep PowerShell open while jobs are running.

   ```powershell
   .\.venv\Scripts\python.exe .\src\server.py --local --port 5000
   ```

   </details>

2. In **Add video**, paste a link or upload a short MP4 you have permission to use. Set the lengths, clip count, and captions for this recording under **Clip length, framing and captions**, then choose **Generate clips**. Choose **Save settings as defaults** if you want those settings for future recordings. You can also change them at any time in **Settings**, along with the export folder.
3. Under **Processing queue**, follow the current step or retry a failed step. Use **Saved videos** to open a recording or find a speaker exchange in a saved conversation.
4. Under **Needs review**, check each cut and approve or reject it. Use **Approved** to export the rendered MP4 or undo approval. You can move rejected clips to recoverable Trash under **Rejected**. The optional cleanup in **Settings** moves the 10 oldest rejected clips to Trash when the list exceeds 50.

On first run, **Try a sample** opens a short original two-speaker recording you can use for practice and export. Its dialogue and graphics were created for EZProp. The speech was synthesized with Carnegie Mellon’s Flite voices. [Flite license](https://github.com/festvox/flite/blob/master/COPYING)

**Discovery and manual editing:** Discover also has a **Video archives** view with publisher, topic, and history filters. **Cut a clip by hand** on the Add video page opens the clip editor in your browser. Drag the handles on the film strip to choose 10 to 30 seconds, add a caption, and create a vertical WebM clip. Use current Chrome or Edge, and download each clip before you close the tab. The processing queue shows current stages, estimated time when enough measurements are available, and elapsed time per stage. Open a saved recording to review clips as each finishes. Under **Saved videos**, turn on **Show deleted videos** to restore a recording moved out of the saved library.

**Finding or importing sources:** Discover shows curated headlines and selected video channels; it does not search all of Rumble or Twitch. Use **With video links**, **Story leads**, or **All**, and **Load more** for additional matches. In local mode, you can pass a candidate link to the importer. Supported imports include direct MP4 URLs and individual finished videos available without sign-in from [yt-dlp-supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md). A listed site or link does not guarantee that import will succeed. YouTube link imports need an existing compatible JavaScript runtime that EZProp setup does not install. Use an authorized MP4 upload when the link cannot be imported.

See also: [Third-party notices](notices.md).

### Optional short-video research sources

The default public sampler needs no account. To add Twitch Clips, use the optional Twitch entries
in the local .env (see .env.example) and restart EZProp. Use a Twitch developer app access token
and numeric broadcaster IDs. Never share your .env file or use a browser login cookie.

For Instagram Reels, Facebook Reels and Rumble, open **Discover > Research coverage and observations**
to import aggregate counts you have permission to use. This is a manual CSV import, not an automatic
crawl or an account connection. Leave counts blank when the platform does not provide them.


### Private research (optional)

Go to **Settings > Connect Cloudflare**. The same button is in **Discover > Research Library**.
Enter the Worker URL and reader key from your operator. A contributor key is
optional; sending stays off unless you opt in. Your findings stay on this
device. Connected devices see **Total approved clips** and approved aggregate comparison counts. No media, transcripts,
or research results belong in GitHub.


### Repository-only update

Save your changes before updating an existing Git checkout. Fetch and fast-forward
main (git pull --ff-only), then run **Start EzProp.cmd**. For a ZIP download,
fetch the current source from GitHub and preserve your existing data and settings.
This is not a signed release; the updater will not install it automatically.


On a device already set up by the research operator, **Connect Cloudflare** checks the connection in one click without asking for a key. Choose **Manual setup** on a new device. Neither action enables uploads.

## NVIDIA speaker colors

The verified NeMo Speech 26.10 Linux image runs locally using Ubuntu WSL 2, Docker Engine, and NVIDIA Container Toolkit on configured installs. This image needs NVIDIA driver libraries even when inference uses CPU. The launcher does not automatically install these tools or download a container. No network or ports are used during inference.

In Settings > General, click **Check GPU compatibility** to enable the GPU mode option only after an actual local test. If the GPU cannot run the model, use CPU mode. This image targets compute capability 8.0 or newer; hardware support alone does not guarantee a pass. Standard captions still work without this runtime.
