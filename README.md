<p align="center"><img width="960" src="docs/ezprop-banner.svg" alt="EZProp: turn long videos into clips worth sharing"></p>

# EZProp

Turn long recordings into captioned clips you can review before exporting. EZProp runs on your Windows PC; the browser is just the interface.

**Built for Politicians, Activists, Marketers, Gamers and more!**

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
| **Export** | Save vertical, square, or landscape video, with separate SRT captions when configured. In **Approved**, use **Export batch** to save selected existing renders, optional SRTs, and a post-copy sheet to a new local folder. |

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
Discover shows the real count, by platform. It samples YouTube Shorts and uses the public Dailymotion and PeerTube search APIs. Optional [Twitch Clips](https://dev.twitch.tv/docs/api/reference/clips) sampling
uses a Twitch developer app access token and up to six broadcaster IDs configured in your local
`.env` (see `.env.example`). No account cookies, clips, or chat are collected. View counts are available
on Twitch Clips; likes and dislikes are not provided by this endpoint. Twitch research is limited to
a small share of the automatic 100-post target and considers only observations from the last 12 hours.
Keep the credentials local. If it stops fetching samples, check the token and channel IDs.

For Instagram Reels, Facebook Reels, Twitch Clips and Rumble, **Discover > Research coverage and
observations** accepts a local metadata CSV with records you have permission to use. Meta's
[Insights APIs](https://developers.facebook.com/docs/insights/overview/) require the appropriate account or
Page access; the import is not a crawler or a platform-wide trend feed. Rumble imports are likewise manual.
Use the on-screen header, timezone-aware publication times, and 8–180 second clips posted within the
last 14 days. Enter only actual aggregate counts; leave missing metrics blank. Imports replace the
previous upload, stay local and separate from the automatic quota, and can be cleared in Discover.
It analyzes title length, description presence and length, visible hashtags, and available engagement, without downloading any footage.
It retries below-target windows, but availability or the app being closed can leave the count below target.
The local cache keeps up to 14 days of public post IDs, dates, hashtags, reach counts, and writing-style summaries, not the original titles, captions, or videos. It does not send your clip text, files, or account data to YouTube. Relevant hashtags are drawn from this sample, ranked using publisher coverage, frequency, recency, public reach, and observed view growth when repeat measurements are available. These are **sample-based suggestions**, not real-time or cross-platform trend rankings. If no relevant tag has enough data, the field stays blank. Set EZPROP_SHORTS_RESEARCH=0 in your .env file and restart to turn off this research. Hosted mode leaves it off.

On the desktop Home page, **Try a sample** opens a credited [Alexander film clip on YouTube](https://www.youtube.com/watch?v=pRSaSwbiMhE) in Add video. It is linked, not bundled. **Try offline sample** keeps the original built-in recording available without an internet connection.

Discover features a rotating selection of Westerns, war films, and heroic epics such as Troy. In **Movie clips**, see the wider mix or search by film, character, or theme. These are film portrayals, not historical sources. Watching opens the original upload; importing is explicit. Check reuse rights before sharing an edit.

### Picker learning

Open **How it works** in the EZProp sidebar for both workflows, learning requirements, and privacy details.
- **Clip a recording:** Home or Discover → Add video → Processing queue → Needs review → Approved → Export. Home shows review and queue shortcuts when there is work waiting. Use **Filter by video** when a clip list contains multiple sources.
- **Make an original video:** Create video → Storyboard → Scenes and narration → Preview and download.

On the local desktop, Basic and on-device Ollama use the researcher’s recently observed clip lengths as a small hint. When enough publishers are represented, the picker gives some weight to the lengths
of above-median-view clips compared within each platform and age band, not across raw view totals.
That is a weak correlation, not evidence that a length drives views. Likes, dislikes and comment
counts stay separate. Where both like and dislike counts are available, a mostly downvoted clip with
at least 20 ratings does not set the high-reach length preference. Comment counts alone do not say
whether people liked the clip, and none of these measures is watch time. It also looks for patterns in the lengths and openings of clips you approved or rejected. It needs enough examples before using either signal and keeps your requested clip lengths, coverage, and non-overlap rules. No additional uploads or API calls. Turn it off in **Settings > Picker learning**; existing clips and decisions stay intact. Newly sampled posts supply duration data, so the public signal may initially show as warming up.

### Editing clips before export

- **Needs review:** Use **Edit subtitles** to fix spoken text without changing the source transcript
  or the clip boundaries. Re-render to see those changes in the review MP4.
- **Add video:** Save named clip and caption presets for repeat jobs, without changing defaults.
- **Approved > Export MP4:** Choose **Stacked speakers** or **Screen over presenter**, then position
  and zoom each panel and generate a preview. These are fixed crops, not automatic tracking.
  **Preview guides** show approximate safe areas for social overlays or titles without changing
  the exported video. Individual export supports manual layouts; batch export uses saved renders.

### Startup updates (optional trust enrollment)

Start EZProp checks for signed app-only releases once a trusted publisher key
is installed. If there is no trusted update or the network is unavailable, it
opens the installed build. See [startup update setup](docs/startup-updates.md).

### Shared research library

Turn on **Research library** under **Settings → General**, then open **Discover → Research library**. EZProp builds a rolling 180-day reference from supported public research scans, separate from your projects, reviews, and CSV imports. Prepare contributions only for public observations you're allowed to redistribute. Downloads and trusted-bundle imports are opt-in; nothing is sent automatically.

Curators can merge bundles and deliver an approved starter pack to new installations. The picker only uses recent shared samples as a weak fallback when local research is insufficient. See [shared research setup](docs/research-library.md).

### Create video (local Windows preview)

Choose **Create video** in the sidebar. Try the example, or paste a short script (one scene per
line). A topic alone starts an editable outline; it does not generate facts. Reorder or edit up to
six scenes. Add your own JPG/PNG/MP4 (20 MB per file) or use the built-in title cards. Scene
videos are muted; an optional local MP3/WAV supplies low-volume background music.
**Narration voice** lets you pick an English narrator and hear a short sample.
For natural voices, run **EZProp Optional Tools.cmd** and choose **5. Natural narration**.
Choose Heart, Sarah, Michael, or Fenrir, with Natural, Calm (slower), or Upbeat (faster) delivery.
The download is optional, runs without admin rights, and does not ship with EZProp. After setup, scripts
stay on your PC. Windows default remains available without the voice pack.

**Render preview** uses the selected voice and FFmpeg, with narration captions burned in
or as a separate SRT. Download the previewed MP4; drafts are session-only and never published.

**Find free-to-use images or videos** searches Wikimedia Commons and shows each accepted file's
reuse terms. It offers public-domain, CC0, and unported CC BY results where the metadata is clear.
Only search terms are sent; media is downloaded after you choose it. Review the original file page
for non-copyright restrictions. Copy the ready-to-paste credits into your post description or
include the downloaded credit text when sharing. The credits retain the author, source, license,
available notices, and edits EZProp applied. CC BY exports ask you to confirm you’ll include
them. An optional eight-second end card per source is off by default and does not replace the
full clickable links. Videos without Commons media get no stock credits.


**Timeline:** Drag scenes in the Video row to reorder them, or use the scene's Move up/Move down
buttons. Undo/Redo reorder changes the order without changing your edits. Zoom in or fit the
project. Click the time ruler or move the playhead to seek in a rendered preview. EZProp-generated
voice and captions follow their scene order and cannot move independently. Under **Import voice or
captions**, bring one MP3/WAV voice track and one UTF-8 SRT track. Drag their separate rows to set
their start times, or enter exact offsets under the upload controls. Imported audio mixes with
narration; overlapping captions show both texts. Imported tracks play only through the last
scene (add a scene or extend its duration if needed). Choose Burned in or Separate SRT to output
captions. The Music row shows its placement
window; set its start and end under Optional background music.

**Scene editing:** Set a minimum scene duration to hold the picture longer than narration or
make a silent scene (blank narration, at least 0.5 seconds). Trim video sources using Clip in and Clip out. Choose Fit inside to keep the
whole picture or Fill frame for a centered crop. Each scene after the first can start with a cut,
crossfade, dip to black, or slide; choose a transition length for the project. Transitions affect
picture only so they do not cut words or shift captions. Short source clips hold their last frame.

For **Burned in** captions, open **Caption style** to set font, size, color, outline, and position.
Separate SRT keeps timing and text but does not carry those styles. Optional music can fade in and
out. Any change invalidates the old preview; render again before downloading.
