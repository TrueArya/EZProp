# Shared research on two devices

1. Choose a private folder service you control. Give invited testers read-only access to the approved snapshot folder only. Give each contributor a private intake drop location with only the rights needed to submit their own bundle. Keep intake, publishing credentials and curator records separate from the approved folder.
2. Set each client's EZPROP_RESEARCH_LIBRARY_FILE to its synced copy of the approved JSON. On contributors' clients, set EZPROP_RESEARCH_CONTRIBUTIONS_DIR to a separate private intake path. Turn on contributions only after consent. Auto-share remains an individual opt-in.
3. Test with synthetic public-metadata samples first. The curator reviews, deduplicates and publishes approved observations after the hold. Approved data must never include user projects, uploads, transcripts, account IDs or private notes.
4. Approved snapshots can hold up to 100,000 records (12 MB). Contributor bundles keep their existing lower limits. Keep the approved snapshot below older client limits until all participants update.

The local tests use separate sender and reader configurations. They do not change remote permissions or upload real data. Live setup needs a selected private destination and a scheduled curator. See the existing research guide for the UTC review workflow.
