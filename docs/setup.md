# EZProp setup and usage

Turn a recording into ranked, captioned clips with EZProp.

## Before running

1. Clone the public EZProp repository on 64-bit Windows and double-click **Start EzProp.cmd**.
2. Approve one-time setup if prompted. It reuses compatible tools, then obtains only missing items: Python 3.12, FFmpeg/FFprobe, the Microsoft C++ runtime, version-pinned Python packages, and a pinned local speech model (up to 141 MiB). Windows or WinGet may show its own prompts. Cloning requires Git. EZProp itself does not need a separate installer or an API key.
3. For optional features, double-click **EZProp Optional Tools.cmd**: NVIDIA speaker colors, YouTube's JavaScript runtime, or Ollama and its separately licensed ranking model. Basic mode selects draft clips by transcript boundaries; it does not analyze editorial perspective or write new post copy.
4. To update, close EZProp, back up your clips/settings, and run git pull from your project folder; preserve `data/`, `.env`, and `.streamlit/secrets.toml`. Prepared dependencies are kept under `%LOCALAPPDATA%\EZProp-Toolkits`; a new folder can reuse them, but its local clips and settings don't move automatically.

If a download fails, rerun Start. If the prepared speech model fails checksum verification, close EZProp, rename the `whisper-base-v1` folder inside `%LOCALAPPDATA%\EZProp-Toolkits\models` to keep it as a backup, then rerun Start. Never disable Windows security to run a dependency.

<details>
<summary>Manual dependency setup and official download links</summary>

| What | Where to get it | Why it is needed |
| --- | --- | --- |
| Python 3.12 (64-bit) | [Python for Windows](https://www.python.org/downloads/windows/) · [Python 3.12 release with Windows installers](https://www.python.org/downloads/release/python-31210/) | Runs EZProp. Enable **Add Python to PATH** during setup if offered. |
| FFmpeg and FFprobe | [FFmpeg downloads](https://ffmpeg.org/download.html) → Windows builds | Cuts, captions, and exports video. Choose a build with **libx264** and **libass**, then add its `bin` folder to PATH. |
| Microsoft Visual C++ Redistributable (x64) | [Microsoft downloads](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) | Windows runtime for local transcription. Install it if it is not already present. |
| Ollama | [Ollama for Windows](https://ollama.com/download/windows) | Ranks clips locally. Open Ollama before using EZProp. The default model's [terms](https://ollama.com/library/qwen2.5:3b/blobs/b5c0e5cf74cf) require requesting a license for commercial use. |
| Deno 2.3+ **or** Node.js 22+ | [Deno](https://docs.deno.com/runtime/getting_started/installation/) · [Node.js](https://nodejs.org/en/download) | **Only for YouTube link imports.** Install one and make it available on PATH. Not needed for your first local MP4. |

**One-time setup (no EZProp installer):** On the GitHub repository, select **Code → Download ZIP**, extract it, and open PowerShell in the project folder (the one with **Start EzProp.cmd**). Then run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements/requirements.txt
```

If desired, use Optional Tools to enable Ollama. The Qwen model is not required for basic clipping and is not bundled.

Install the Python packages as shown above. The first local transcription or face-tracking job may download its corresponding model. NVIDIA speaker colors use the separate verified setup below.

</details>

## NVIDIA speaker colors (Windows, optional)

NVIDIA replaces Sherpa for speaker-colored captions. NVIDIA only separates voices; Faster Whisper still transcribes, and Ollama still ranks clips. No NVIDIA GPU or cloud account is needed for the Windows CPU build. Normal MP4 processing without speaker colors does not need this component.

1. Download the Windows x64 CPU ZIP and pinned q8_0 GGUF directly from their official pages:
   https://github.com/NVIDIA/NeMo-Speech.cpp/releases/tag/v0.3.1
   https://huggingface.co/nvidia/Nemotron-3-Diarization/blob/f667ed73aee57d40cc39428eb768b4fd87a0a29e/Nemotron-3-Diarization.q8_0.gguf
2. In the EZProp folder, after creating the Python environment, run:
   .\.venv\Scripts\python.exe src/setup_nvidia.py "$HOME\Downloads\nemo-speech-0.3.1-windows-x86_64-cpu.zip" "$HOME\Downloads\Nemotron-3-Diarization.q8_0.gguf"
3. Under **Add video > Clip length, framing and captions > Speaker colors**, choose **Auto-detect** to use two colors only when two distinct voices are clearly detected. Otherwise the clip uses regular captions. **On** retains the existing explicit speaker-color mode and reports an error if the verified runtime is unavailable. **Off** skips speaker detection.

Setup verifies the pinned SHA-256 for both downloads before unpacking. EZProp also checks the model and native runtime files before use. The NVIDIA executable is not Authenticode-signed; matching checksums verify integrity, not absence of security defects. The speaker-caption command receives local WAV and model paths; it does not use a hosted service. OS-level network isolation of the native program was not verified. Keep Windows and dependencies patched. Speaker labels and captions can be wrong, especially for crosstalk or noisy audio; review before publishing.

Third-party notes for redistribution:
- NVIDIA NeMo-Speech.cpp v0.3.1: Apache 2.0. Preserve the license, copyright, NOTICE and third-party notices, and identify modifications when applicable. Installed copies of upstream notices are in data/models/nvidia/licenses.
  https://github.com/NVIDIA/NeMo-Speech.cpp/blob/v0.3.1/LICENSE
  https://github.com/NVIDIA/NeMo-Speech.cpp/blob/v0.3.1/NOTICE
  https://github.com/NVIDIA/NeMo-Speech.cpp/blob/v0.3.1/THIRD_PARTY_NOTICES.md
- NVIDIA Nemotron-3-Diarization q8_0: OpenMDW 1.1. If distributing the model, include the full license and applicable copyright and origin notices. The model is separate from the runtime.
  https://openmdw.ai/license/1-1/
- The upstream Windows ZIP includes Microsoft Visual C++ DLLs governed by separate terms. Do not repackage the ZIP or DLLs without verifying your rights under Microsoft's terms. Prefer user downloads from the official source with checksum checks.
  https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files
- Preserve any notices for other exact release dependencies. This README is not a security audit or legal clearance. Qwen's commercial-use terms remain a separate issue. Do not include installed model files, recorded media, logs, credentials, or the local Python environment in a distributable source ZIP.

## Instructions

1. Double-click **Start EzProp.cmd** in the project folder. It starts EZProp and opens your browser. If port 5000 is in use, the launcher stops and shows `error: ezprop already open` (error code 2). It does not open another port or close what is already running. For manual startup, run the command below in the EZProp folder and open [localhost:5000](http://localhost:5000). Keep that PowerShell window open while jobs are running.

   ```powershell
   .\.venv\Scripts\python.exe src/server.py --local
   ```

   For a desktop icon, create a shortcut to **Start EzProp.cmd** rather than moving the file.

2. In **Add video**, paste a link or upload a short MP4 you have permission to use. Set the lengths, clip count, and captions for this recording under **Clip length, framing and captions**, then choose **Generate clips**. Choose **Save settings as defaults** if you want those settings for future recordings. You can also change them at any time in **Settings**, along with the export folder.
3. Under **Processing queue**, follow the current step or retry a failed step. Use **Saved videos** to open a recording or find a speaker exchange in a saved conversation.
4. Under **Needs review**, check each cut and approve or reject it. Use **Approved** to export the rendered MP4 or undo approval. You can move rejected clips to recoverable Trash under **Rejected**. The optional cleanup in **Settings** moves the 10 oldest rejected clips to Trash when the list exceeds 50.

On first run, **Try a sample** opens a short original two-speaker recording you can use for practice and export. Its dialogue and graphics were created for EZProp. The speech was synthesized with Carnegie Mellon’s Flite voices. [Flite license](https://github.com/festvox/flite/blob/master/COPYING)

**Discovery and manual editing:** Discover also has a **Video archives** view with publisher, topic, and history filters. **Cut a clip by hand** on the Add video page opens the clip editor in your browser. Drag the handles on the film strip to choose 10 to 30 seconds, add a caption, and create a vertical WebM clip. Use current Chrome or Edge, and download each clip before you close the tab. The processing queue shows current stages, estimated time when enough measurements are available, and elapsed time per stage. Open a saved recording to review clips as each finishes. Under **Saved videos**, turn on **Show deleted videos** to restore a recording moved out of the saved library.

**Finding or importing sources:** Discover shows curated headlines and selected video channels; it does not search all of Rumble or Twitch. Use **With video links**, **Story leads**, or **All**, and **Load more** for additional matches. In local mode, you can pass a candidate link to the importer. Supported imports include direct MP4 URLs and individual finished videos available without sign-in from [yt-dlp-supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md). A listed site or link does not guarantee that import will succeed.

See also: [Third-party notices](notices.md).

### Optional short-video research sources

The default public sampler needs no account. To add Twitch Clips, use the optional Twitch entries
in the local .env (see .env.example) and restart EZProp. Use a Twitch developer app access token
and numeric broadcaster IDs. Never share your .env file or use a browser login cookie.

For Instagram Reels, Facebook Reels and Rumble, open **Discover > Research coverage and observations**
to import aggregate counts you have permission to use. This is a manual CSV import, not an automatic
crawl or an account connection. Leave counts blank when the platform does not provide them.
