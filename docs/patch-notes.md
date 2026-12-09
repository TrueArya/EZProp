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
