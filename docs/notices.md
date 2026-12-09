# Third-party, privacy, and media notices


- **Media rights and accuracy:** Use material you have permission to process and republish. Review cuts, caption accuracy, and context before sharing. Finding a public link does not grant reuse rights.
- **Privacy:** Local transcription, ranking, and speaker detection run on your PC with the default local providers. Content discovery, link imports, and first-use model downloads need the internet. If you enable hosted OpenAI processing, the audio or transcript needed for that step is sent to the service. Live Buffer draft testing uploads the selected clip to Buffer; dry runs make no Buffer requests.
- **Sharing a copy:** Use the public repository as the distribution source. Leave out `data/`, `.venv/`, `.env`, `.streamlit/secrets.toml`, caches, logs, local launchers that point elsewhere, and personal recordings or exports. Keep `.env.example`. Have recipients obtain third-party runtimes, binaries, Python packages, and models from their upstream sources rather than bundling your installed copies.
- **Updates:** Get the latest files from the public GitHub repository. Keep your old folder until you have backed up your local data and settings. Cloning a new copy does not migrate your library or update an existing installation.

<details>
<summary>Third-party terms for release maintainers</summary>

The current setup installs or downloads dependencies separately. If a future release bundles software, models, fonts, or binaries, inventory the **exact artifacts and versions** first. Keep required license texts, copyrights, and NOTICE files with the release; provide corresponding source when required. This summary is not a clearance to redistribute.

| Component | What to check before bundling |
| --- | --- |
| Python, Visual C++, Deno or Node.js | See the [Python license and bundled notices](https://docs.python.org/3.12/license.html), [Microsoft redistribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files), [Deno license](https://github.com/denoland/deno/blob/main/LICENSE.md), and [Node.js license and notices](https://github.com/nodejs/node/blob/main/LICENSE). Link to Microsoft's installer rather than including it unless you have redistribution rights. |
| FFmpeg / FFprobe | The license depends on the build. An FFmpeg build that includes libx264 is GPL, not LGPL-only. See [FFmpeg's legal guide](https://ffmpeg.org/legal.html). If bundling, review the precise build's license, notices, and corresponding-source obligations. |
| Ollama and the ranking model | [Ollama's runtime is MIT](https://github.com/ollama/ollama/blob/main/LICENSE). The separate [Qwen2.5 3B Research License](https://ollama.com/library/qwen2.5:3b/blobs/b5c0e5cf74cf) calls for a license request for commercial use and specifies notices and other conditions for distribution. Do not assume the runtime license covers the model. |
| Python packages | Use [requirements.txt](../requirements/requirements.txt) and the installed wheel metadata for an inventory. Keep the exact license files for Streamlit, Requests, MediaPipe (Apache 2.0); Faster Whisper and filelock (MIT); python-dotenv (BSD-3-Clause); and NumPy (multiple notices). Also check dependencies pulled in at install, including CTranslate2, ONNX Runtime, PyAV, and the server packages. A README summary does not replace their notices. |
| yt-dlp and its extras | [yt-dlp's licensing notes](https://github.com/yt-dlp/yt-dlp#licensing) distinguish its Unlicense source/Python distribution from standalone PyInstaller builds that include GPLv3+ code. Review [yt-dlp-ejs](https://github.com/yt-dlp/ejs/blob/main/LICENSE) and the third-party packages installed by the `default` extra separately. |
| Optional natural narration | [Kokoro-82M model](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0), [kokoro-onnx](https://pypi.org/project/kokoro-onnx/0.5.0/) (MIT), and [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) (MIT). This setup neither ships nor installs the model, voices, or wheels. Do not bundle the runtime or [eSpeak NG](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) (GPL-3.0-or-later) without reviewing the exact wheel notices and source obligations. See the upstream project for historical packaging terms. |
| NVIDIA and its model (not included) | Previous installations may have used [NeMo-Speech.cpp v0.3.1](https://github.com/NVIDIA/NeMo-Speech.cpp/tree/v0.3.1) and a [separately licensed Nemotron model](https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e). Neither is distributed or installed by this setup. The upstream Windows bundle's Microsoft runtime has separate terms. |
| Local speech and auto-framing models | Setup separately retrieves the [pinned Faster Whisper base model](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66). The [Google Face Landmarker](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker) may be downloaded on first use of automatic framing. Neither is bundled. |

**Release recommendation:** Keep binary and model downloads separate, choose and test a commercially suitable default ranking model before a commercial release, and generate a versioned license inventory from the final distributed files.

</details>

<details>
<summary>Optional: customer accounts, privacy settings, and Buffer testing</summary>

- **Settings:** See [.env.example](../.env.example). The defaults use Faster Whisper `base` and Basic ranking. Ollama/Qwen is not part of core setup. Override executable paths with `FFMPEG` and `FFPROBE`. Hosted options use `TRANSCRIPTION_PROVIDER=openai` or `RANKING_PROVIDER=openai` plus `OPENAI_API_KEY`. The hosted paths have not been verified in this update.
- **Customer accounts:** Run `.\.venv\Scripts\python.exe src/server.py --create-account customer@example.com` and enter a password at the prompt. Start `server.py` without `--local`, then sign in. Customer mode accepts uploads, with links stored as references; it does not offer arbitrary local paths or link downloads. Keep the server running while jobs process. Back up `data/private` or the directory configured by `EZPROP_STORAGE`. For network access, use an HTTPS reverse proxy with WebSocket forwarding and set `EZPROP_ORIGIN` to the exact public origin. Never expose local mode.
- **Buffer:** Dry run is the default. For a separately authorized live test, see `BUFFER_*` in [.env.example](../.env.example). Use connected test channels and the required scopes (`account:read`, `assets:write`, `posts:write`). The adapter can [upload media](https://developers.buffer.com/guides/hosting-media.html) and [create drafts](https://developers.buffer.com/examples/create-draft-post.html), not publish publicly. Dry-run and simulated behavior were tested; authenticated media uploads and real draft creation remain unverified. If a retry is flagged as uncertain, check the destination for an existing draft before trying again.

</details>

### Discovery refresh and publishers

- On the Windows desktop app, open **Discover** and click **Refresh** to fetch current results rather than wait for the 30-minute cache.
- Under **Find new publishers**, search for a topic or name on YouTube. Use **View channel** to check a result and **Follow** to add it to **Video archives**. Following is optional and local; it does not subscribe your YouTube account or download videos. A followed channel contributes up to 30 public uploads per fetch.
- **Deep search** tries up to five YouTube queries and returns up to 40 new channels. It is slower than Find publishers. It does not follow channels or download videos.
- **Unfollow** removes the channel from the custom list, not videos already imported. The existing preset list is unchanged.

Followed publishers also appear under **Discover → Public feeds** and on Home under **Today’s snapshot**. YouTube channels supply videos; in **Find new publishers → Followed publishers**, use **Add article feed** with the publisher’s official HTTPS RSS/Atom URL to include articles. Nothing is downloaded to your clip library automatically.
