# Private shared research

## Legacy local-folder tests

1. For an offline or legacy test, choose a private folder service you control. Give invited testers read-only access to the approved snapshot folder only. Give each contributor a private intake drop location with only the rights needed to submit their own bundle. Keep intake, publishing credentials and curator records separate from the approved folder.
2. Set each client's EZPROP_RESEARCH_LIBRARY_FILE to its synced copy of the approved JSON. On contributors' clients, set EZPROP_RESEARCH_CONTRIBUTIONS_DIR to a separate private intake path. Turn on contributions only after consent. Auto-share remains an individual opt-in.
3. Test with synthetic public-metadata samples first. The curator reviews, deduplicates and publishes approved observations after the hold. Approved data must never include user projects, uploads, transcripts, account IDs or private notes.
4. Approved snapshots can hold up to 100,000 records (12 MB). Contributor bundles keep their existing lower limits. Keep the approved snapshot below older client limits until all participants update.

The local tests use separate sender and reader configurations. They do not change remote permissions or upload real data. Live setup needs a selected private destination and a scheduled curator. See the existing research guide for the UTC review workflow.


## Private Cloudflare pilot

The owner keeps two separate, private R2 buckets behind an HTTPS Worker. The
approved-data reader cannot send or edit anything. The contributor credential
can submit public-metadata bundles but cannot list or retrieve the inbox or
publish a snapshot. The curator credential is never given to desktop clients.

Set the pilot origin and a reader credential on each enrolled test device.
Windows devices can use a user-encrypted reader key file; other deployments
can inject the role key via a protected process environment. Only set a separate
contributor credential when that device is authorized to share. Use thresholds
and permissions from the existing curator review flow and never distribute the
owner role. Users must explicitly consent before sending; setting a key is not
consent. Nothing is sent to an unconfigured service. Without working cloud
access, EZProp keeps operating with its available local research.

Current pilot: role isolation and one synthetic submission verified live. No real
research uploaded. Confirm source redistribution permissions and schedule a
single owner curator before enabling timed publication. Do not commit .env,
encrypted role files, production research, or admin tools with credentials.


## Count-only Cloudflare upgrade

1. Deploy the compatible Worker in deploy/research/ to the existing private
   pilot. Keep both R2 buckets private and the three existing role secrets in
   Cloudflare; do not copy credentials into Git or a build.
2. Run the owner-only curator with --metadata-output pointing to a separate
   JSON file. Only the count document (e.g. {"v":2,"n":27}) belongs in the
   approved bucket; curator rows and the inbox never go there.
3. In EZProp on Windows, open Discover > Research Library > Connect private
   research to Cloudflare. Enter the Worker URL, a reader key, and optionally a
   contributor key. Verify and connect. Windows protects locally stored keys.
4. Test an opted-out account, a permitted reader, an opted-in contributor, and a
   curator separately. GitHub receives code and docs only. Do not publish totals
   or real observations to GitHub.

The owner can publish the metadata-only JSON using
deploy/research/sync_research.py --app . --origin <worker-url> publish <metadata.json>.
Enter only the curator key in the masked prompt; do not paste it in chat or commit it.


## Publication boundary

Only code and documentation are candidates for GitHub main. Do not create a
remote branch, release, or tag for this update. Cloudflare stays private and
separate: the existing pilot supports the empty approved library, while the
count-only Worker must be deployed by the operator before publishing new totals.


On a device already set up by the research operator, **Connect Cloudflare** checks the connection in one click without asking for a key. Choose **Manual setup** on a new device. Neither action enables uploads.
