## P002 | Main source update

- Discover adds the Library of Congress Folklife feed and eight browse-only archives. Search and publisher controls are separate by tab.
- Create Video adds scene navigation, a fallback timeline when drag-and-drop is unavailable, and recovery for damaged previews. Credits now correctly cover audio on extra tracks. Trim and duration controls are visible on the scene card, and Auto-preview refreshes after edits. Turn it off to render manually. Downloads still require a current render.
- Submitting the same video link with the same settings reuses its queued or running job. Invalid uploads fail cleanly; temporary storage errors can be retried. Link downloads are capped at 1 GiB.
- Speaker detection can run on CPU when the separate NVIDIA tooling is installed. GPU mode checks compatibility; standard captions remain available. If the face model cannot download, regular auto-framed clips keep the full source in view.
- Research adds half-quota and Limitless modes, keeps sharing opt-in, and can learn from approved aggregate comparisons. Device-linked history and automatic approval are not enabled by default.
- Optional Buffer sign-in supports a registered HTTPS callback. Downloads do not include a configured Buffer account, client settings, or API key.

Verification: 359 app tests passed against the staged code on Windows. An earlier snapshot passed 355 tests in both Standard and Deep runs. No separate release or signed updater package accompanies this source update.

### Changes published on GitHub main

- Silent MP4s can be picked from visible motion. Add your own local Windows voiceover to eligible silent clips without replacing the original.
- New captions remove invalid timestamps and strongly overlapping duplicate words. Review captions before sharing.
- Create video adds timeline snapping, split at playhead and three timed background audio lanes. Generated narration and captions stay scene-bound.
- Stock images can come from Wikimedia Commons and The Met Open Access. Source credits stay with imported media.
- Shared research supports larger approved snapshots and shows its connection status. Contributions remain private and opt-in.
- Buffer drafts, five output shapes, 480p to 2160p, port selection, signed update checks, and optional 14-day Trash cleanup are included.

These changes are on GitHub main. No beta, tag, or GitHub Release was published for this update. Public Buffer sign-in needs separate configuration. The private research pilot is live; its count-only Worker upgrade is not deployed.


### Research counts

- Shows short labels and counts for findings on your device.
- Adds a visible **Connect Cloudflare** button in Settings and Discover > Research Library. Uploads remain opt-in.
- The staged Worker returns one unique-clip total and no contributor breakdown, media, or private results.


### Verification on Windows

- Functionality: 294 automated app tests passed (134.3 s); 17 Cloudflare Worker checks passed locally. Verified silent import and voiceover output, audio-lane export, local research controls, and drafting without posting.
- Efficiency: the approved grand-total payload was 18 bytes versus 6,500,022 bytes for 100,000 synthetic rows. The old payload contained individual records; the new one contains only the count. Local processing medians were 266 ms versus 0.006 ms, before network traffic.
- Repeatable synthetic media checks: a 2.2-second silent clip through voiceover took 0.64 s median; a 3.5-second multi-track export took 0.73 s median (three runs each, including fixture creation and checks). These are not long-video or speech-recognition benchmarks.
- Running port 5000 returned the initial HTML in 16 ms median across 10 loopback requests. This is server response time, not browser rendering.
- Not part of this validation: live deployment of the count-only Worker, public Buffer OAuth or posting, a clean-machine prerequisite download, and Qwen inference.


- Follow-up: **Connect Cloudflare** now connects in one click on an enrolled device; manual setup is still available. Thirteen focused app tests and a live read-only connection check passed. No research was uploaded.

- Setup clarification: the official source ZIP already includes the publisher public key. Extracted copies can check for signed releases; Git checkouts still use Git. No signed release was published by this change.
