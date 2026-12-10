<p align="center"><img width="960" src="docs/ezprop-banner.svg" alt="EZProp: turn long videos into clips worth sharing"></p>

# EZProp

Turn interviews, podcasts, and long recordings into captioned shorts on your Windows PC. Find footage in Discover, review suggested cuts, or build a short video from scratch. Local clipping needs no account or subscription.

**[Quick start](#quick-start) · [Features](#features) · [Setup guide](docs/setup.md) · [Third-party notices](docs/notices.md)**

## Quick start

1. **Get the files.** Extract the Windows ZIP, or clone the repository if you use Git.
2. **Start EZProp.** Double-click **Start EzProp.cmd** in the extracted folder. Approve one-time setup if prompted. It installs only missing essentials.
3. **Make a clip.** Open **Home → Try a sample**, or upload an MP4 you have permission to edit in **Add video**. Follow it in **Processing queue**, review it in **Needs review**, then save it from **Approved**.

No account or API key is required for local clipping. If the browser doesn't open, use the address printed by Start EzProp. The default is [localhost:5000](http://localhost:5000).

**Port busy?** If EZProp is already open, the launcher takes you to it. If another app owns the port, choose **Find another port**. See the [port troubleshooting steps](docs/setup.md#if-the-port-is-busy) or open [README.txt](README.txt) for a plain-text quick start.

<details>
<summary>Clone with Git instead</summary>

Install [Git for Windows](https://git-scm.com/downloads/win) if needed, then run:

```powershell
git clone https://github.com/TrueArya/EZProp.git
cd EZProp
```

</details>

## Features

| Area | What you can do |
| --- | --- |
| **Discover** | Browse public feeds, search video archives, and find publishers to follow. Existing results stay usable while archives refresh. Open **Publishers** for automatically discovered channels ranked by views on their most-viewed matching video. Follow channels to prioritize their new videos and linked article feeds in Home, with room for major news from other sources. |
| **Generate** | Transcribe locally, set clip lengths and caption styles, and generate draft cuts without a ranking model. |
| **Review** | Approve, reject, or restore cuts before exporting. Check captions and context before sharing. |
| **Export** | Save MP4s in five shapes, with optional separate SRT captions. In **Approved**, use **Export batch** to save selected existing renders, optional SRTs, and a post-copy sheet to a new local folder. |

**Core-only Windows setup:** Setup installs only the essentials, and Basic ranking does not use Ollama or Qwen. Setup does not ship or install NVIDIA speaker-color tools, Kokoro voice packs, or Deno/Node. On a clean PC, use standard captions, Windows narration, and authorized MP4 uploads or supported direct media links. YouTube link imports require a compatible runtime already installed outside EZProp setup. Existing tools and user data are left alone. [See setup and known limits](docs/setup.md).

## Recently added features

- Repeated clicks on the same link with the same settings reuse the active import instead of queuing duplicates. See [Patch Notes](docs/patch-notes.md) for the full update.

- Optional Buffer sign-in can use a public HTTPS callback. See the [Buffer setup guide](docs/buffer-connect.md). Personal keys remain a separate option.
- Create video's stock image search includes The Met's CC0 Open Access collection as well as Wikimedia Commons. Imported media retains its source credit.
- **Shared research: private setup.** Set a separate read-only approved snapshot and a private contribution inbox. Enable contribution and auto-share consent inside EZProp. The repository does not include a live storage URL, credentials, or user data.
- **About EZProp → Patch Notes** shows the notes packaged with this build. It does not show private planning notes.
- The optional **Qwen model pack** is separate. The repository does not contain model weights or enable a model automatically. See [Qwen setup](docs/qwen-model-pack.md).

## Output formats

Choose aspect ratio and resolution in Add video (or Settings for new clips), Approved → Export MP4, or Create video → Export. Choose 9:16, 16:9, 1:1, 4:5 or 4:3, from 480p through 2160p. The menu shows actual pixels for each shape. The question marks beside both settings suggest when to use each option. High resolutions take longer and cannot restore missing source detail. Batch export copies existing renders without changing their dimensions.

## Optional Buffer draft export

Open **Settings > Buffer draft export**. Both choices are visible:
- **Connect Buffer:** Sign in and approve access when this installation has a secure sign-in address.
- **Enter an API key:** Paste your own key in the masked field. Choose your workspace and channels.
  The key stays in this tab's session; it is not written to disk. Use **Disconnect Buffer** to clear it.

Choose connected YouTube Shorts, Instagram Reels, or Facebook Page Reels channels. In a video's **Publishing queue**, approve and render a clip, then select one
clip and destination. Or open an approved clip's **Export MP4**, generate a preview, and choose **Send to Buffer** to send that exact export. **Send one draft to Buffer** uploads the MP4 and caption without
scheduling or posting it. In **Create video**, render a current preview and open **Buffer draft export** under Preview to send it as an unscheduled draft with its media credits. Only the MP4 and post text are sent; download separate SRT files if needed. Twitch isn't part of this workflow.

**For your own PC (default port 5000):** Create a dedicated personal key in
[Buffer > Settings > API](https://publish.buffer.com/settings/api). Turn off every
permission except:

- `account:read`: find your Buffer workspace and connected channels.
- `assets:write`: upload the video you choose.
- `posts:write`: create the draft. Buffer grants broader post and queue access under
  this permission; EZProp uses it only to create unscheduled drafts.

Do not paste a key into chat or include it in GitHub or a release. For an optional persistent
local setup instead of the tab-only form, keep the key in your private local `.env`. Set `BUFFER_DRAFTS_ENABLED=true`, `BUFFER_API_KEY`, `BUFFER_ORGANIZATION_ID`,
and the channel ID for each destination you choose (see `.env.example`). Restart
EZProp. A personal key is for your own installation; don't share it with other users.
It does not require a new port or a local certificate.

**For an app other people connect to:** use a public
[Buffer App Client](https://developers.buffer.com/guides/building-apps.html) with the same
three permissions. Register the exact HTTPS callback for the EZProp origin (see
`.env.example`). The standard local HTTP address is not itself an OAuth callback. For a local install, use the registered HTTPS return page described in the Buffer setup guide. Tokens stay in memory and expire; reconnect when needed.

## Trash retention

In **Settings → Trash and rejected clip cleanup**, you can opt in to permanent deletion after 14 days in EZProp Trash. Existing items with no recorded Trash date get a new 14-day grace period. Cleanup runs while the local app is open and the queue is idle. Exported files and connected services are not touched.

## Updating

For packaged Windows installs, use **Settings → EZProp updates → Check for updates**. If a newer signed release is available, EZProp restarts to install it only when no jobs are queued or running. Your projects and settings stay in place. Pre-releases, drafts and files from a branch are not installed by this button.

For Git checkouts, close EZProp and make sure no clip jobs are running, then run `git pull` from your EZProp folder. Start the app again. Keep `data/`, `.env`, and `.streamlit/secrets.toml`; these are local files and aren’t part of the repository. Compatible toolkits are reused.

## Project layout

- `src/`: application, local server, clip pipeline, and setup helpers
- `assets/`: the studio’s look and icons, manual clip editor, and built-in sample
- `requirements/`: Windows dependency lists
- `docs/`: setup and third-party notices
- `tests/`: regression tests (run `.\.venv\Scripts\python.exe tests\run_tests.py` after [manual dependency setup](docs/setup.md))

Your imported videos, audio and images stay on the PC with the default local providers. Create video uses temporary per-user local files while rendering; download the exports you want to keep. Public discovery and first-run downloads use the internet. Hosted transcription or publishing requires separate setup. Read the [privacy and attribution notes](docs/notices.md) before sharing clips.

### Social suggestions in Needs review

Edit the suggested title, caption, and optional hashtags independently. Use **Save edits** to keep a draft, or **Approve** to keep the text with the clip. These fields do not change video subtitles or publish anything. If you post manually, copy the fields you want to use.

While EZProp is open in desktop mode, a background task targets **200 distinct public short-video posts per rolling 12 hours**.
Discover shows the real count, by platform. It samples YouTube Shorts and uses the public Dailymotion and PeerTube search APIs. Optional [Twitch Clips](https://dev.twitch.tv/docs/api/reference/clips) sampling
uses a Twitch developer app access token and up to six broadcaster IDs configured in your local
`.env` (see `.env.example`). No account cookies, clips, or chat are collected. View counts are available
on Twitch Clips; likes and dislikes are not provided by this endpoint. Twitch research is limited to
a small share of the automatic 200-post target and considers only observations from the last 12 hours.
Keep the credentials local. If it stops fetching samples, check the token and channel IDs.

For Instagram Reels, Facebook Reels, Twitch Clips, Kick Clips and Rumble, **Discover > Research coverage and
observations** accepts a local metadata CSV with records you have permission to use. Meta's
[Insights APIs](https://developers.facebook.com/docs/insights/overview/) require the appropriate account or
Page access; the import is not a crawler or a platform-wide trend feed. Kick Clips and Rumble Shorts use authorized CSV imports only. Their public links appear in Research coverage; no streaming accounts or unofficial endpoints are used.
Use the on-screen header, timezone-aware publication times, and 8–180 second clips posted within the
last 14 days. Enter only actual aggregate counts; leave missing metrics blank. Imports replace the
previous upload, stay local and separate from the automatic quota, and can be cleared in Discover.
It analyzes title length, description presence and length, visible hashtags, and available engagement, without downloading any footage.
It starts on launch if that UTC slot has not run and samples small batches every two hours, anchored at 00:00 UTC. Closed time isn't backfilled. Availability or time spent closed can leave the count below target. **Discover → Research library** shows the local counts and the read-only shared summary.
The local cache keeps up to 14 days of public post IDs, dates, hashtags, reach counts, and writing-style summaries, not the original titles, captions, or videos. It does not send your clip text, files, or account data to YouTube. Relevant hashtags are drawn from this sample, ranked using publisher coverage, frequency, recency, public reach, and observed view growth when repeat measurements are available. These are **sample-based suggestions**, not real-time or cross-platform trend rankings. If no relevant tag has enough data, the field stays blank. Set EZPROP_SHORTS_RESEARCH=0 in your .env file and restart to turn off this research. Hosted mode leaves it off.

On the desktop Home page, **Try a sample** opens the original offline practice video. **Watch film example**
links to the previous film example for viewing only; its reuse rights are not verified.

### Health & Medicine and media reuse

Open **License Info** near **Settings** in the sidebar for a plain-English guide to stock licenses,
crediting media, and the rules for selected Discover sources.

**Discover > Public feeds** and **Video archives** both offer a **Health & Medicine** topic. Public feeds links to FDA MedWatch, UK MHRA alerts, European Medicines Agency updates,
official FDA videos, and external PubMed searches and medicine references. Alerts, articles and YouTube copies
are link-only. Individually reviewed downloads, starting with the [FDA FASTER Act toolkit](https://www.fda.gov/food/food-allergies/faster-act-social-media-toolkit),
can be imported from the publisher's original file into **Create video** as scene visuals. Silent visuals do not
go through speech-based clipping. Keep the health context, date, and credit when sharing.
A study lead or regulatory listing is not medical advice or permission to reproduce the source.

**Use this video** checks for an audio track on supported public links. Videos with audio go to **Add video**;
video-only links go to **Create video**. When a check cannot verify the tracks, **Add video** keeps the link
and explains the uncertainty. The audio check does not download the video or verify its reuse rights.

The rest of Discover, Today's Snapshot, video archives, movie clips and followed publishers are public
discovery leads, not a licensed media library. The app does not verify reuse rights for those items,
external videos or user uploads. Verify the rights for your intended use before clipping or publishing.
For licensed stock, use **Create video > Discover** and review the individual Commons source and license:
Public Domain, CC0, or CC BY (attribution required). Check credit requirements and any additional restrictions.


Discover features a rotating selection of Westerns, war films, and heroic epics such as Troy. In **Movie clips**, see the wider mix or search by film, character, or theme. These are film portrayals, not historical sources. Watching opens the original upload; importing is explicit. Check reuse rights before sharing an edit.

### Picker learning

Open **About EZProp** in the sidebar. **How it works** covers the workflows and picker, **License Info** explains reuse, and **Privacy Notice** explains what stays local and when data is shared.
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

### Startup updates

The official GitHub source ZIP already includes the public key beside
**Start EzProp.cmd**. No separate key setup is needed. When you launch the
extracted Windows copy, EZProp checks for a newer signed GitHub Release.
If none is available or you're offline, it opens your installed copy.
Git checkouts use Git to update. See [startup updates](docs/startup-updates.md).

In **Discover > Research library**, **Reset quota** beside the 12-hour public clip count starts a fresh 200-clip allowance and queues one extra batch without deleting any findings or shifting the regular UTC schedule. One reset is available every two hours.

### Study actual clips on this PC

The usual background research batch also watches up to 20 reusable Wikimedia Commons clips when enough new ones are available. It runs once per two-hour UTC slot while EZProp is open. It samples frames and sound across the clip and uses the verified local speech model, when installed, to check the first 16 seconds for spoken openings. It keeps up to 200 local measurement summaries, not footage or transcripts. This does not fetch video from TikTok, Facebook, or YouTube, count toward the public-stat quota, share observations, infer watch time, or change editing defaults.

### Shared research library

**Use shared research** is on by default when a trusted snapshot is available. **Contribute public research** is off by default. Enable it only if you want EZProp to keep eligible public observations for contributions. In **Discover → Research library**, explicitly download each bundle or send it to a configured submissions folder for curator review. Your projects, reviews, and CSV imports stay out. Auto-share is off by default. The separate Auto-share switch can send only eligible future observations for the platforms and private submissions folder you approve.

Curators can merge bundles and deliver an approved starter pack to new installations. The picker only uses recent shared samples as a weak fallback when local research is insufficient. See [shared research setup](docs/research-library.md).

### Create video (local Windows preview)

Choose **Create video** in the sidebar. Try the example, or paste a short script (one scene per
line). A topic alone starts an editable outline; it does not generate facts. Reorder or edit up to
six scenes. Add your own JPG/PNG/MP4 (20 MB per file) or use the built-in title cards. Scene
videos are muted. The **Audio** tab lets you find reusable music and sounds on Wikimedia Commons, upload MP3/WAV/Ogg (up to 10 MB), or record in your browser. Add up to three background audio tracks and set the volume, timing, and fades for each. Recordings stay on your PC.
**Narration voice** lets you pick an English narrator and hear a short sample.
Windows narration is included through your PC's built-in voice. A clean setup does not install a neural voice pack, and narration scripts stay on your PC.

**Auto-preview** updates after you finish an edit and pause. Each silent scene needs a duration.
Turn it off to use **Render preview** manually. Download the current MP4 with burned-in
captions or a separate SRT. Buffer drafts are not scheduled or posted automatically.

**Find free-to-use images or videos** searches Wikimedia Commons and shows each accepted file's
reuse terms. It offers public-domain, CC0, and unported CC BY results where the metadata is clear.
Only search terms are sent; media is downloaded after you choose it. Review the original file page
for non-copyright restrictions. Copy the ready-to-paste credits into your post description or
include the downloaded credit text when sharing. The credits retain the author, source, license,
available notices, and edits EZProp applied. CC BY exports ask you to confirm you’ll include
them. An optional eight-second end card per source is off by default and does not replace the
full clickable links. Exports without credited stock get no stock credits.


**Timeline:** Drag scenes in the Video row to reorder them, or use the scene's Move up/Move down
buttons. Undo/Redo reorder changes the order without changing your edits. Zoom in or fit the
project. Click the time ruler or move the playhead to seek in a rendered preview. EZProp-generated
voice and captions follow their scene order and cannot move independently. Under **Import voice or
captions**, bring one MP3/WAV voice track and one UTF-8 SRT track. Drag their separate rows to set
their start times, or enter exact offsets under the upload controls. Imported audio mixes with
narration; overlapping captions show both texts. Imported tracks play only through the last
scene (add a scene or extend its duration if needed). Choose Burned in or Separate SRT to output
captions. Turn on **Auto-generate captions from imported voice** to transcribe the audio locally using the installed speech model. These captions follow the imported voice. You can also bring your own SRT. Set the placement of each background track in **Audio**.

**Scene editing:** Set a minimum scene duration to hold the picture longer than narration or
make a silent scene (blank narration, at least 0.5 seconds). Trim video sources using **Trim start** and **Trim end** on the scene card. Choose Fit inside to keep the
whole picture or Fill frame for a centered crop. In **Framing & transitions**, pick a scene
entrance or exit: cut, crossfade, dip to black, slides, wipes, or circle close. Hover or focus a label
to preview it. An explicit exit overrides the next entrance; the last exit uses black. Set project
transition duration in **Export settings**. Effects do not shift audio or captions. Short clips hold their last frame.

For **Burned in** captions, open **Caption style** to set font, size, color, outline, and position.
Separate SRT keeps timing and text but does not carry those styles. Optional music can fade in and
out. Edits that affect the video hide download until the current preview is ready.

Discover keeps source links for Fox News, Fox Business, ReasonTV, Al Jazeera English,
Ligonier Ministries, American Battlefield Trust, Historic Royal Palaces, CBN News,
One America News Network, Movieclips, Focus Features, AP, Reuters, Open Yale Courses, and the
UN Audiovisual Library of International Law, without the one-click
video import button. This is a discovery UI rule, not a determination of a license.


### Private research (optional)

Go to **Settings > Connect Cloudflare**. The same button is in **Discover > Research Library**.
Enter the Worker URL and reader key from your operator. A contributor key is
optional; sending stays off unless you opt in. Your findings stay on this
device. Connected devices see **Total approved clips** and approved aggregate comparison counts. No media, transcripts,
or research results belong in GitHub.


### Getting repository updates

Update your existing checkout from main or download the source from GitHub.
Updating main does not create a GitHub Release or trigger the signed updater.
Keep your existing settings and data. Never copy credentials into a download
or into Git.


On a device already set up by the research operator, **Connect Cloudflare** checks the connection in one click without asking for a key. Choose **Manual setup** on a new device. Neither action enables uploads.


[Quick Start (plain text)](Quick%20Start.txt) | [Patch notes](docs/patch-notes.md) | [Patch notes (plain text)](docs/patch-notes.txt)

On a Windows PC enrolled for curator access, open **Discover > Research Library > Curator Review** to summarize and review the private inbox without opening JSON. Publishing the approved total and aggregate patterns requires the updated gateway. See [Curator Review](docs/research-library.md#curator-review-on-the-enrolled-windows-pc).


## Discover and timeline update (December 9, 2026)

Discover adds the Library of Congress Folklife feed and eight browse-only video archives. Open the original video on its source site; a catalog listing does not grant download or reuse rights. In Create video, use Previous/Next Scene or the bracket keys ([ and ]) to jump between scenes.

### NVIDIA speaker colors (Windows with the verified WSL runtime)

When configured, speaker detection uses the local CPU by default. In **Settings → General**, select **Check GPU compatibility** before enabling optional GPU mode. An unsupported or failed GPU run keeps or retries CPU mode. Audio stays on your PC. See [speaker setup](docs/setup.md#nvidia-speaker-colors).
