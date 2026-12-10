# EZProp research library

## Run research now

In **Discover > Research Library**, **Research Clips** queues up to half the
remaining public-clip allowance, rounded down (49 left means up to 24).
It does not reset the quota or move the scheduled research slots.

**Limitless research** bypasses only EZProp's local clip quota. It runs paced
batches of up to 34 public observations and waits at least one minute between
batches. Source restrictions, permissions, and sharing settings still apply.
Select **Stop**, or close EZProp, to end the run. Source availability can make
any batch finish below its target. This is public metadata research, not a
promise to watch or download every video.

## On your PC

**Settings → General → Use shared research** is on by default. It reads any
trusted configured or imported snapshot without contributing anything. Turn it
off to stop reading; saved files are retained.

**Contribute public research** is separate and off by default. It archives
eligible public observations already cached or found by the existing researcher
(EZPROP_SHORTS_RESEARCH can separately disable that background scan). Turning
contributions off stops archiving and sending but doesn't stop reading shared data.

The archive keeps one current observation per clip for up to 180 days, with a
25,000-clip cap. It stores only platform, a fingerprint of the public clip ID,
days, duration rounded to five seconds, and a broad view-count band. A blank
band means no count was available. The fingerprint supports deduplication, not
an anonymity guarantee for the public post.

No search or viewing history, raw titles, descriptions, links, media, transcripts,
private projects, reviews, account identifiers, credentials, Twitch account samples,
or private CSV observations are included. Auto-share is off by default. Do not
redistribute observations unless you have permission to do so.

## Between installations

1. In **Discover → Research library → Share clip info**, select approved
   platforms and confirm permission. Download the bundle to send yourself, or
   click **Send to shared submissions** when the operator has configured an
   existing separate, locally synced incoming directory via
   EZPROP_RESEARCH_CONTRIBUTIONS_DIR. This never writes the curated snapshot.
   Imported bundles are not re-exported in contributions.
   To opt into future sharing, use the **Auto-share** switch and confirm the
   platforms and private destination. It sends new eligible background
   observations after each completed batch, not the existing archive. Turning
   it off stops future sends. Changing the submissions folder requires fresh consent.
2. A curator reviews contributions, then merges approved files, keeping one entry
   per clip and preferring the newer day:

       .\.venv\Scripts\python.exe src/research_library.py --output shared-research.json existing.json contribution.json

3. Users can import the curated JSON file. To provide a starter pack automatically,
   a release maintainer can ship an approved file as assets/research_seed.json.
   Or the operator can set EZPROP_RESEARCH_LIBRARY_FILE to the absolute path of a
   trusted, locally synced JSON file. EZProp rereads it when accessing the library.
   No shared server, bundled data, or sync provider is configured by default.

## Published benchmarks

An approved-reader folder can also hold a separate aggregate short-video
benchmark. Discover shows it as read-only reference material. It is not a
contribution, does not count toward research totals, and never changes ranking.

## Reviewed private pilot

Keep unreviewed submissions separate. After checking permission and content, move
approved JSON contributions to a local reviewed folder (maximum 20 per compile).
One curator writes the snapshot. Preview first; this makes no changes or uploads:

    .\.venv\Scripts\python.exe src/research_library.py --reviewed-inbox C:\EZPropTest\reviewed --output C:\EZPropTest\shared-research.json

The preview shows counts, size, hint eligibility, and a review ID. For a private smoke test, use synthetic contributions and a disposable folder. To apply a reviewed
snapshot, rerun the same command with --apply-review and the exact review ID.
Changes to the inbox, current snapshot, or day require a new preview. If an input
is invalid, no replacement is written. The last good snapshot remains readable
while an update is being prepared.

After verifying the disposable test, keep the detailed snapshot in the
curator's private workspace. For the Cloudflare pilot, publish only the
approved grand total, not the per-clip snapshot. The legacy local file option
is for explicitly trusted offline reference bundles. Keep a backup before
replacement; don't run two curators against the same inbox or package private
research with the repository.

Shared data stays separate from live platform counts and local review history.
Only recent data with at least 25 different clips each on two supported platforms
can guide the picker when local research is insufficient. This is a weak length
hint, not a prediction of views.

## Automatic approval pilot (curator only)

Keep three separate locations: private incoming submissions, a private curator
ledger outside the synced reader directory, and an approved-only directory.
Grant named pilot readers **view only** on the approved directory. Never share
the parent, incoming directory, or ledger with readers. Restrict submissions
to authenticated, approved contributors. Manual curator review stays available.

Run this command on one always-on curator machine, once each hour on UTC
boundaries (including 00:00 UTC). The same command records first receipt and
publishes mature, unchanged submissions at the applicable midnight boundary.
Nothing is backdated from file timestamps. Changed files restart the hold.
Move pending files out of the intake to veto them. Archive processed files as
needed; the inbox accepts at most 100 at a time. Only allow platforms whose
redistribution terms you have verified. Permission is a curator decision.

    .\.venv\Scripts\python.exe src/research_curator.py --inbox C:\EZPropPilot\incoming --output C:\EZPropPilot\approved\shared-research.json --ledger C:\EZPropCurator\receipts.sqlite3 --allow-platform PeerTube

The 48-hour hold starts at first valid receipt on the curator machine. The
first UTC midnight after it ends is the approval cutoff, so the wait is usually
48 to 72 hours, plus any curator downtime. Only validated minimized public
observations from allowed platforms are merged. Readers only receive the
approved snapshot. The command does not set sharing permissions, install a
schedule, run on reader PCs, or grant public access.


## Compact shared metadata

The screen shows device-only findings such as early cuts and opening questions as
short labels plus counts. Rescans of an identical file do not increment the
editing counts. The private shared service returns just a deduplicated grand
total, not a portable list of clip fingerprints and not anyone's personal
results. You can still use a trusted local reference bundle for ranking hints.

With explicit opt-in, a pending public-metadata submission may include bounded
clip fingerprints for deduplication by the curator; no audio, video, transcript,
or personal findings are included. The owner keeps the detailed curator data
private and publishes only the versioned aggregate count. This format does not
share local reports across devices; each device sees its own findings.

## Curator Review on the enrolled Windows PC

In **Discover > Research Library**, open **Curator Review (owner only)**.
Choose **Refresh private inbox**, select a submission, and click
**Summarize submission**. The summary shows the eligible unique clips by
platform, the latest observation date, and how many clips are new to the local
approval ledger. Older or invalid records cannot be approved.

Select only platforms for which you have verified permission to share aggregate
metadata. Approve selected platforms, or reject the submission. These decisions
stay on the curator PC and do not delete Cloudflare objects. Use one curator PC,
back up its private ledger, and archive reviewed inbox objects if the cloud inbox
fills. Do not copy the curator enrollment or ledger to a source archive.

**Publish approved research** is a separate, confirmed action. It requires the
updated Worker and a reader connection to the same gateway. It shares only the
approved total and aggregate patterns, and will not overwrite an unexpected
cloud total. Legacy gateways can still accept count-only contributions.

## How EZProp learns from shared research

At **Discover > Research Library > Share clip info**, the consent covers
compact editing signals for eligible public clips. Already-enabled auto-share
continues with its old fields until you confirm the new consent. Ordinary
metadata is still accepted when the updated gateway is unavailable. Authorized
contributors can optionally pair a local example with a matching public clip ID
using the CSV in the same sharing controls. Footage and transcripts stay local.

The curator reviews contributions and approves platforms as before. EZProp
deduplicates approved clips across users in the private curator ledger. It
compares higher- and lower-view bands within platform, creator group, and age
range. A shared pattern needs at least 20 samples on each side and three
platform/creator groups. One approved document includes the unique clip total and
pattern numerators and denominators. It never returns clip fingerprints, creator
groups, per-contributor results, links, recordings, or transcripts. Reader
devices pull the approved summary automatically when shared research is on.

There is no separate comparisons tab. Under **Curator Review**, use **Publish
approved research** to preview and publish the compiled metadata with the updated Worker. Existing count-only readers still receive the same
total. Unreviewed uploads cannot change the summary. The private ledger rotates
pattern evidence after 28 days but keeps clip identities to deduplicate totals.

A stronger threshold gates any suggestions: 60 measured clips on each side,
five platform/creator groups, and a difference large enough to stand out from
sampling noise. Even then, shared research is a small nudge for eligible
Discover results, a clip-length preference within the requested range, or a
suggestion in the Creator timeline. It is not model training, a promise of
virality, or a reason to cut necessary context or rewrite saved projects.

### Your contribution results

New submissions from the Windows app include a random private receipt. Keep
using the same installation and open **Discover > Research Library > Your
contribution results** to check the receipt. Only the holder can retrieve the
submission's platform and pattern counts, review state, and how many approved
clips were new. Receipts are available from the service for 90 days; saved
results remain on this PC. Older submissions made without a receipt cannot be
linked retroactively. Review sends the private result without publishing the
shared total. A failed return can be retried from Curator Review.

The shared reader feed remains separate: it has approved totals and aggregate
patterns only. It does not reveal individual contribution results or keys.
