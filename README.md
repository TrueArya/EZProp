<p align="center"><img width="960" src="docs/ezprop-banner.svg" alt="EZProp: turn long videos into clips worth sharing"></p>

# EZProp

Turn long recordings into captioned clips you can review before exporting. EZProp runs on your Windows PC; the browser is just the interface.

**[Quick start](#quick-start) · [Features](#features) · [Setup guide](docs/setup.md) · [Third-party notices](docs/notices.md)**

## Quick start

1. Install [Git for Windows](https://git-scm.com/downloads/win) if needed, then clone the repository:
   ```powershell
   git clone https://github.com/TrueArya/EZProp.git
   cd EZProp
   ```
2. Double-click **Start EzProp.cmd**. Approve the one-time setup if prompted. It reuses compatible tools and installs only missing essentials. No separate EZProp installer or API key.
3. Open **Home → Try a sample**, or upload an MP4 under **Add video**. Generate clips, review them under **Needs review**, then export from **Approved**.

If the browser doesn’t open, visit [localhost:5000](http://localhost:5000). For manual dependency setup, [see the setup guide](docs/setup.md).

## Features

| Area | What you can do |
| --- | --- |
| **Discover** | Browse public feeds, search video archives, and find publishers to follow. Existing results stay usable while archives refresh. Open **Publishers** for automatically discovered channels ranked by views on their most-viewed matching video. Follow channels to prioritize their new videos and linked article feeds in Home, with room for major news from other sources. |
| **Generate** | Transcribe locally, set clip lengths and caption styles, and generate draft cuts without a ranking model. |
| **Review** | Approve, reject, or restore cuts before exporting. Check captions and context before sharing. |
| **Export** | Save vertical, square, or landscape video, with separate SRT captions when configured. |

**Optional tools:** Run **EZProp Optional Tools.cmd** for NVIDIA speaker colors, YouTube import support, or Ollama ranking. The Qwen model is a separate download with its own commercial-use terms. [See the notices](docs/notices.md).

## Updating

Close EZProp and make sure no clip jobs are running, then run `git pull` from your EZProp folder. Start the app again. Keep `data/`, `.env`, and `.streamlit/secrets.toml`; these are local files and aren’t part of the repository. Compatible toolkits are reused.

## Project layout

- `src/`: application, local server, clip pipeline, and setup helpers
- `assets/`: the studio’s look and icons, manual clip editor, and built-in sample
- `requirements/`: Windows dependency lists
- `docs/`: setup and third-party notices
- `tests/`: regression tests (run `.\.venv\Scripts\python.exe tests\run_tests.py` after [manual dependency setup](docs/setup.md))

Your footage stays on the PC with the default local providers. Public discovery and first-run downloads use the internet. Hosted transcription or publishing requires separate setup. Read the [privacy and attribution notes](docs/notices.md) before sharing clips.

### Social suggestions in Needs review

Edit the suggested title, caption, and optional hashtags independently. Use **Save edits** to keep a draft, or **Approve** to keep the text with the clip. These fields do not change video subtitles or publish anything. If you post manually, copy the fields you want to use.

While EZProp is open in desktop mode, a background task targets **100 distinct public short-video posts per rolling 12 hours**.
Discover shows the real count, by platform. It samples YouTube Shorts and uses the public Dailymotion and PeerTube search APIs.
It analyzes title length, description presence and length, visible hashtags, and available engagement, without downloading any footage.
It retries below-target windows, but availability or the app being closed can leave the count below target.
The local cache keeps up to 14 days of public post IDs, dates, hashtags, reach counts, and writing-style summaries, not the original titles, captions, or videos. It does not send your clip text, files, or account data to YouTube. Relevant hashtags are drawn from this sample, ranked using publisher coverage, frequency, recency, public reach, and observed view growth when repeat measurements are available. These are **sample-based suggestions**, not real-time or cross-platform trend rankings. If no relevant tag has enough data, the field stays blank. Set EZPROP_SHORTS_RESEARCH=0 in your .env file and restart to turn off this research. Hosted mode leaves it off.

On the desktop Home page, **Try a sample** opens a credited [Alexander film clip on YouTube](https://www.youtube.com/watch?v=pRSaSwbiMhE) in Add video. It is linked, not bundled. **Try offline sample** keeps the original built-in recording available without an internet connection.

Discover features a rotating selection of Westerns, war films, and heroic epics such as Troy. In **Movie clips**, see the wider mix or search by film, character, or theme. These are film portrayals, not historical sources. Watching opens the original upload; importing is explicit. Check reuse rights before sharing an edit.
