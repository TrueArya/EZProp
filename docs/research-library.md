# EZProp research library

## On your PC

Enable **Settings → General → Research library**. It is off by default. It
archives eligible observations from the existing public researcher, which you
can separately turn off with EZPROP_SHORTS_RESEARCH. When you enable the library
it can reuse eligible observations already cached on your PC. Turning it off
stops archiving and use of shared hints, but keeps previously saved files local.

The archive keeps one current observation per clip for up to 180 days, with a
25,000-clip cap. It stores only platform, a fingerprint of the public clip ID,
days, duration rounded to five seconds, and a broad view-count band. A blank
band means no count was available. The fingerprint supports deduplication, not
an anonymity guarantee for the public post.

No search or viewing history, raw titles, descriptions, links, media, transcripts,
private projects, reviews, account identifiers, credentials, Twitch account samples,
or private CSV observations are included. There are no automatic uploads. Do not
redistribute observations unless you have permission to do so.

## Between installations

1. In **Discover → Research library → Prepare a contribution**, select approved
   platforms, confirm permission, and download the bundle. Send it yourself to
   your curator. Imported bundles are not re-exported in contributions.
2. A curator reviews contributions, then merges approved files, keeping one entry
   per clip and preferring the newer day:

       .\.venv\Scripts\python.exe src/research_library.py --output shared-research.json existing.json contribution.json

3. Users can import the curated JSON file. To provide a starter pack automatically,
   a release maintainer can ship an approved file as assets/research_seed.json.
   Or the operator can set EZPROP_RESEARCH_LIBRARY_FILE to the absolute path of a
   trusted, locally synced JSON file. EZProp rereads it when accessing the library.
   No shared server, bundled data, or sync provider is configured by default.

Shared data stays separate from live platform counts and local review history.
Only recent data with at least 25 different clips each on two supported platforms
can guide the picker when local research is insufficient. This is a weak length
hint, not a prediction of views.
