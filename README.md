# Hakku (హక్కు, "right")

> Your work was blocked. Your evidence shouldn't be scattered.

Hakku helps a union caseworker turn a blocked Hyderabad delivery or ride-hailing rider's
screenshots and voice note into a dated, rule-checked complaint packet, with the
deadlines that already run from the block kept in view.

**AI extracts. The rider verifies. Code checks the mechanical rules. A caseworker judges the rest and approves.**

Built for WeMakeDevs Winter Hacks 2026 (AWS) by team AegisLoop. All work in this repository
was done after 2026-12-17 08:00 IST.

**This winter:** festive orders, wedding season and late rides home through the fog. A rider
blocked in these weeks loses work when it counts, and the law's deadlines can start running at
once. Hakku keeps the evidence together and the deadlines in view.

**Live:** https://main.dlk4dr37e4chv.amplifyapp.com · **Replay a synthetic case, no login:**
https://main.dlk4dr37e4chv.amplifyapp.com/replay

> Not legal advice. Hakku never says a block is illegal. It reports what was or was not
> found in the material the rider provided, and a caseworker approves every packet.
> Filing happens outside Hakku, through the platform's official channel.

## Status

| Part | State |
|---|---|
| Rule engine (gates, checks, judgment routing, deadlines) | **Built, tested** (`layers/hakku_core/hakku_rules`) |
| Working-day calendar | **Built, tested**; bundled 2026/2027 holiday lists are partial and marked unverified |
| Case status machine (never "Filed" without acknowledgement) | **Built, tested** |
| Intake: caseworker creates case + rider link, consent and union authorisation, presigned upload, seal on arrival (SHA-256, file-signature check, duplicate detection, Object Lock), submit | **Built, tested; deployed and run live** with a synthetic case |
| Hash-chained case event log with chain verification | **Built, tested** |
| SAM stack (DynamoDB, S3 Object Lock + KMS, Cognito, HTTP API, Step Functions, Scheduler) | **Deployed** to ap-south-1 (stack `hakku-demo`, 69 resources); passes `cfn-lint` and `sam validate --lint` |
| Step Functions pipeline: read evidence (Bedrock) + transcribe -> rider confirms -> rules -> packet -> verify -> caseworker approves -> reminders; escalation on any timeout or failure | **Built, tested; run live end to end** with a synthetic case: real model output read the notice correctly, the rider confirmed, rules and packet ran, the case paused for the caseworker |
| Rider fact confirmation, caseworker approval (identity check, judgments, overrides, edited packet re-verified), filing acknowledgement | **Built, tested** |
| Deterministic English packet + verifier for packet and translation | **Built, tested; run live**: a Telugu packet passed the verifier on the deployed stack |
| Deadline reminders (EventBridge Scheduler one-time schedules, 2-minute demo reminder on synthetic cases) | **Built, tested** with a fake scheduler |
| Rider screens (language, consent, questions, upload + voice note, confirm facts) in Telugu, Hindi, English | **Built**; walked in headless Chromium; the same API calls were run against the deployed stack |
| Judges' replay at `/replay` (no login; the synthetic case at three stages, read-only) | **Built**; checked in headless Chromium against a real-mode build |
| Caseworker console (queue, new case link, evidence, facts, rule result, packet, review, approve, record acknowledgement, event chain) | **Built**; walked in headless Chromium against preview data produced by the real pipeline (`scripts/make_preview_fixture.py`); Cognito sign-in smoke-tested |

## Legal basis and what is verified

| Source | Read directly? |
|---|---|
| Telangana Act 21 of 2026 ([PRS copy](https://prsindia.org/files/bills_acts/acts_states/telangana/2026/Act21of2026TG.pdf)) | Yes |
| Commencement (G.O.Ms.No.7, reported 2026-06-02) | No |
| Rules, G.O.Ms.No.18 (2026-11-14) | **No.** Every Rule-level value is flagged `verify: true` |
| Telangana general holidays 2026 / 2027 | **No.** Only national holidays and Formation Day are listed |

The rule pack refuses to load if any item citing the Rules has `verify: false` while
`sources.rules.read_directly` is false. Missing holidays make deadlines earlier, never later.

## Rule engine

`layers/hakku_core/hakku_rules/data/rulepacks/tg-act21-2026.yaml` holds every value and
citation; `engine.py` holds the logic. The engine:

- reads **only rider-confirmed facts** and lists any unconfirmed ones it ignored;
- runs applicability gates first (Telangana, Board registration, platform size, IDRC confirmed);
  a non-Telangana case stops with "Telangana rule pack does not apply";
- runs mechanical checks with results `found`, `not_found_in_material`, `not_applicable`,
  `ask_rider` (earlier notice mentioned but not uploaded) or `waiting_for_confirmed_fact`;
- routes judgment items (reason specificity, due enquiry, claimed exceptions, partial
  restrictions, human approval of automated blocks) to the caseworker, never deciding them;
- treats a platform's exception ("fraud", "threat") as **claimed**, never established;
- computes deadlines from the earlier of the notice and block dates (the safer anchor),
  rolls calendar-day deadlines off non-working days while showing the original date,
  and flags any deadline whose holiday calendar is unverified or missing.

Every output item carries its citation, `verify` flag and rule-pack version.

### Tests

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest -q
```

```bash
cd web && npx vitest run
```

Until G.O.Ms.No.18 is read, tests check **mechanics only**: deadline amounts come from a
fixture rule pack with deliberately non-legal values, and holidays from fixture calendars.
A banned-words test scans all wording, the rule pack and engine output for "illegal",
"violation" and similar.

## Architecture (ap-south-1)

| Layer | Service |
|---|---|
| Web (rider intake, caseworker review, replay) | Amplify Hosting (React), Cognito `caseworker` group |
| API | API Gateway HTTP API + Lambda (Python 3.13, SAM); route throttling |
| Pipeline | Step Functions Standard with two `waitForTaskToken` pauses (rider confirms, caseworker approves) |
| Evidence | S3 versioning + Object Lock + SSE-KMS; SHA-256 per file. A hash proves integrity since upload, not authenticity |
| Reading screenshots and PDFs | Amazon Bedrock Mantle (Chat Completions, SigV4): Qwen3 VL 235B, forced tool call; PDF pages rendered to images in Lambda (pypdfium2) |
| Voice | Transcribe batch te-IN / hi-IN (Urdu has no locale: via hi-IN, flagged low confidence) |
| Rule engine | Lambda + YAML rule pack (this repo) |
| Reminders | EventBridge Scheduler one-time schedules -> Lambda -> SES (verified addresses only) |
| Data | DynamoDB single table: `CASE#id` / `META`, `EVIDENCE#`, `PROPOSAL#`, `FACT#`, `EXTRACTION#`, `TRANSCRIPT#`, `RULES#latest`, `DRAFT#lang`, `REVIEW`, `FILING`, `EVENT#000001`... |

Storage and compute run in ap-south-1. Model requests go to the Amazon Bedrock Mantle endpoint
in ap-south-1 (`bedrock-mantle.ap-south-1.api.aws`), signed with the Lambda's own role; no
cross-Region inference profile is used.

### Deploy

```bash
sam build
```

```bash
sam deploy
```

Full steps, including the frontend and teardown, are in `docs/DEPLOY.md`. The models are
template parameters (`ExtractModelId`, `DraftModelId`, optional `FallbackModelId`); the demo
uses `qwen.qwen3-vl-235b-a22b-instruct` for both. The evidence bucket uses
Object Lock in **compliance mode** for the demo: locked objects cannot be deleted by
anyone until retention ends, so the bucket is retained on stack deletion.

### Web app (`web/`)

Landing page (`/`): a winter night over Hyderabad, drawn with canvas and CSS (no animation
libraries): snow that drifts away from the cursor or finger and settles on the wordmark, and
the case flow and AWS services revealed on scroll. Every page shares the snowy header. Motion
follows the device's "reduce motion" setting, and a **Turn snow on / Pause snow** switch lets
the visitor choose.

Rider flow: choose language, consent and union authorisation, five short questions
(including "any earlier warning?"), add screenshots and a voice note, send. Each file is
hashed on the phone, uploaded straight to S3, and shown as locked once the server has
sealed it, with the first characters of its fingerprint.

```bash
cd web && npm ci && npm run dev
```

With `VITE_API_URL` unset, the app runs a **local preview**: an in-browser stand-in for
the API, with a banner saying no backend is connected. Set `VITE_API_URL` to the stack's
`ApiUrl` output to use the real API (and `VITE_USER_POOL_ID`, `VITE_USER_POOL_CLIENT_ID`
for the console).

Caseworker console: `/cw`. In preview it shows one synthetic case whose data was produced
by running the real pipeline code locally (moto, Bedrock replaced by a fixed reading of the
synthetic notice; translation reported as unavailable). Regenerate it with
`python scripts/make_preview_fixture.py`. In the preview, the rider's suggested facts are
fixed examples and say so.

- The rider link's token is moved from the URL fragment into session storage and removed
  from the address bar on load.
- Telugu and Hindi interface strings are **draft translations**; have a fluent speaker
  review them. The legal consent text is English-only until reviewed translations exist,
  and the screen says so.
- Amplify Hosting: the demo is a manual deployment (a zipped `web/dist`); `amplify.yml` is
  for a GitHub-connected app instead. Either way, add the rewrite rule so `/r/<case>` serves
  `index.html`. Steps in `docs/DEPLOY.md`.

### Intake design

- A caseworker creates a case (`POST /cases`). The rider link carries a random token in the
  URL fragment (`/r/<case>#t=<token>`), so it never reaches server logs; only its SHA-256 is
  stored. Links expire after 3 days. A wrong token or another case's id gets the same 404.
- Nothing can be uploaded until the rider records consent and union authorisation
  (versioned text in `hakku_rules/data/consent/`).
- Uploads go straight to S3 with a presigned POST that enforces content type and size.
  The bucket has Object Lock enabled but no default retention; an EventBridge rule
  triggers the seal function, which hashes the exact uploaded version, checks the file's
  signature bytes against the declared type, flags duplicates by hash, compares with the
  hash the phone computed (if sent), and only then locks that version. A file that fails
  the check is deleted and the rejection is recorded.
- Every change is an event in a hash chain (`EVENT#000001`, ...). The event and the case
  update are written in one DynamoDB transaction conditioned on the sequence number, so
  concurrent writers cannot fork the chain. `GET /cases/{id}` reports whether the chain verifies.

### Pipeline design: where AI is and is not used

- **Reading files (Bedrock).** One call per screenshot or PDF, forced to fill a fixed tool
  schema. Code validates every value, masks phone numbers and e-mails, and merges the
  results into *proposals*, each tied to the evidence id and quote it came from. Text in an
  image that tries to instruct the model is treated as data and flagged. A failed read
  means the rider types that fact; nothing is guessed.
- **The rider decides the facts.** The confirmation screen shows each proposal beside its
  screenshot; low-confidence ones are highlighted. Only confirmed facts are stored as
  `FACT#` items, and the console shows any the rider changed.
- **Rules (no AI).** The engine reads confirmed facts only and stores the result with its
  SHA-256.
- **Packet.** English comes from a fixed template. Bedrock only translates it. A verifier
  rejects a translation whose dates, times, numbers, provisions or placeholders differ from
  the English; a caseworker's edit is checked the same way. Banned words are rejected.
- **The caseworker decides the rest.** Approval needs an identity check and the
  caseworker's own view on each judgment item; overriding a check needs a reason. Approval
  gives "Ready for filing". A case becomes "Filed (acknowledgement recorded)" only when the
  caseworker records an acknowledgement reference and date; deadlines that run from filing
  are then computed and scheduled.
- **Failures stop safely.** A pause that times out (3 days for the rider, 7 for the
  caseworker) or a failed step is recorded on the case and flagged in the queue.

API note: rider routes live under `/r/cases/{id}/...` (capability link, no login);
caseworker routes are `/cases`, `/queue`, `/cases/{id}`, `/cases/{id}/approve`,
`/cases/{id}/filed` (Cognito JWT).

## Evaluation

`eval/` holds 18 labelled synthetic screenshots (Telugu, Hindi, English, plus edge cases such
as a hidden instruction to the model and a customer's phone number) and a harness that runs
them through the production extraction path and reports per-field accuracy and critical
failures. It has been checked with a dry run; **no model has been scored yet**. See
`eval/README.md`.

## Limits (stated, not hidden)

- The Rules text and official holiday lists have not been read; affected values are flagged.
- The Welfare Board, GRO and Appellate Authority were not visibly operational as of Dec 2026;
  those routes are shown as information only.
- Hakku cannot see the platform's side of a case.
- All demo cases are synthetic and labelled "SYNTHETIC CASE: dramatised".
- The model has run live on synthetic cases only (it read the notice correctly, and the
  Telugu packet passed the verifier), but extraction accuracy is unmeasured until the
  evaluation set runs.
- The identity check is a recorded caseworker attestation, simulated in the demo.

## AI tools used

- Claude Code (Anthropic): most of the code, tests, SAM template, evaluation set and docs.
- Inside the product: Amazon Bedrock models read screenshots into *suggested* facts and
  translate the English packet. They make no decisions.
- _(add every other AI tool used before submission; see `docs/WRITEUP.md`)_

Submission drafts: `docs/WRITEUP.md` and `docs/VIDEO_SCRIPT.md`.
