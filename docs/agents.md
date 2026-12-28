# One project, two agents, one Glean library

[简体中文](agents.zh-CN.md)

## Preview three records without a server

On macOS or Linux use Python 3.12 and Node.js with npx. Install on the agent machine. For one agent use only `-a codex` or `-a claude-code`. Start a new session after installation.

```sh
npx -y skills@1.12.2 add bearea/Glean -g -a codex claude-code --skill glean-notebook glean-sync -y
skills="$HOME/.agents/skills"
book="$skills/glean-notebook"
cli="$book/scripts/glean.py"
batch="$skills/glean-sync/examples/launch.jsonl"
python3 "$book/scripts/sync.py" "$batch" --source meeting --source codex --source email
```

Expect three notes in preview mode. The bundled example is fictional. Preview prints the body locally. Keep it out of logs. Run the following steps in the same shell.

## Connect to your own Glean

Start your server first. In Settings → Glean access keys, make a read-only key. Replace the address with your trusted HTTPS origin for a remote installation. Enter the key only at the hidden terminal prompt. Use a separate profile per client. The file contains plaintext credentials with mode 0600. Configure your agent to use the same profile path. Keep provider keys on the server.

```sh
export GLEAN_CLI_CONFIG="$HOME/.config/glean-reader/credentials.json"
python3 "$cli" auth configure --base-url http://127.0.0.1:8787
python3 "$cli" auth status
```

## Write to a test library, then switch back to read-only

Configure a text model for post-import summaries first. Create a separate key with import permission in that same account. Importing can trigger paid processing and send content to configured providers. Use the correct server address again. Skip this block to stay offline.

```sh
(
  export GLEAN_CLI_CONFIG="$HOME/.config/glean-writer/credentials.json"
  python3 "$cli" auth configure --base-url http://127.0.0.1:8787 &&
  python3 "$cli" import capabilities &&
  python3 "$book/scripts/sync.py" "$batch" --source meeting --source codex --source email --apply --wait
)
python3 "$cli" scope --date-from 2025-05-04 --date-to 2025-05-05
```

Copy the scope_id, then use `python3 "$cli" search offline --scope SCOPE_ID` and `python3 "$cli" read EVIDENCE_ID --before 1 --after 1`. A search scope narrows a query. A read key can access the account’s library.

> Ask glean-notebook to compare the May 4 meeting and May 5 Codex note first, then include Maya’s email. For each claim show the source, date and exact words. Who still owes us a test? Was the release approved?

First pass, testing is unconfirmed. Second pass, all 20 notes synced. Release approval remains unknown. In a new Claude Code conversation, ask for the missing approval using the same library. A full review requires scanning every page until scan_complete. A missing source is a gap.

## Leave a development note for the next chat

Once connected, try these prompts in Codex with your project name. Start with the reader profile. Make the writer available only for an approved import. Keep keys out of chat.

> $glean-notebook Find decisions about illustrated imports in Glean over the last two weeks. Compare the original wording with current tests. List unresolved questions. Leave the code alone.

> $glean-sync Preview only the decisions from this session, why we rejected uploading a whole folder, the actual test results and outstanding checks. Include a commit ID if available. Omit code, logs and private paths. Wait for review.

> Save the reviewed preview to the designated test library. Return its recording ID, then read it back to verify the reason we ruled out uploading a whole folder.

In a fresh Claude Code session with a separate read key for that library, try this.

> /glean-notebook Look up the previous illustrated import work. Compare it with the private.png test in server/tests/test_rich_documents.py. Why did we reject uploading the whole image directory? Label any inference if the original decision is missing.

Look for two separate citations, one to the saved decision and one to the current test. Code alone cannot establish what the team decided.

## Pack an illustrated guide locally

The included fictional review has one screenshot. For your own guide, place `![Queue after reconnecting](images/queue.png)` under the relevant step. Review text, rights, visible details and metadata. Use a dedicated folder and simple PNG, JPEG or WebP filenames. The local packer refuses missing files and remote image syntax. Check the list before running the second block.

```sh
python3 "$book/scripts/illustrate.py" "$book/examples/review.md" review.zip
```

```sh
(
  export GLEAN_CLI_CONFIG="$HOME/.config/glean-writer/credentials.json"
  python3 "$cli" import illustrated review.zip --id demo-review-01 --wait &&
  python3 "$cli" import status --illustrated-id demo-review-01
)
```

Check import_complete and image_coverage.complete, then open the note and verify placement. Ask the agent to translate captions while preserving UI labels. Put searchable text in the body.

## Schedule only what you choose

Use these prompts with your own scheduler, in library time. The skills run on demand. They do not install connectors, maintain source checkpoints or schedule jobs themselves.

> 18:30 — Prepare a private preview for project Beta since each source’s last successful run. Use selected Codex or Claude results, bookmarked Chrome excerpts, the named OA ticket, flagged email and manually forwarded SMS. Keep owner, event time, finding and source ID. Exclude secrets, OTPs, signatures and unrelated people. Wait for approval. Advance each checkpoint only after successful import.

> 09:00 — Read yesterday’s Daily Echo and compare open decisions with newer evidence. Cite sources, flag missing days, show changes since the previous review and suggest one question. If there is no report, read the notes. Do not contact anyone.

Enable a text provider to generate Daily Echo. Scheduling and cross-day updates are separate settings. The sample dates are historical. Use a matching scope instead of yesterday. For your own batch follow [the sync format](../server/skills/glean-sync/SKILL.md). Repeat identical events with the same ID. Stop on conflicts. A partial failure may leave earlier notes saved.
