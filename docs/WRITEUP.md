# Hakku: a rule-checked case file for blocked gig workers in Telangana

> WeMakeDevs Winter Hacks 2026 submission, team AegisLoop. Items marked **TODO** need the team
> before submitting.

**Live:** https://main.dlk4dr37e4chv.amplifyapp.com · **Judges' replay, no login:**
https://main.dlk4dr37e4chv.amplifyapp.com/replay

## Who it's for, this winter

Srinu (dramatised) delivers food in Hyderabad. Winter is when he can earn: New Year's Eve
orders, wedding season, late rides home through the fog. On 31 Dec at 21:40, in the middle of
the rush, his ID is blocked with one line of text. He does not know whether the platform
followed the law, or that a legal clock may already be running. His union caseworker can help,
but only once his screenshots and voice note are gathered, dated and preserved.

Hakku is for that moment: the rider gets one link, in Telugu, Hindi or English, and the
caseworker gets a rule-checked case file with the deadlines in view, so a block in the season
that matters most does not end in silence.

## The problem

A delivery or ride-hailing worker's ID can be blocked in a moment, often with a one-line
message. In an exploratory survey of 60 workers in December 2025, 45% had a block or
suspension; among those, only 52% got a reason. (Exploratory survey, 60 workers, Dec 2025.)

Telangana's Platform Based Gig Workers Act (Act 21 of 2026) now gives registered workers
rights when this happens: written notice, valid reasons, and a complaint route with time
limits. The Rules (G.O.Ms.No.18) followed on 14 Nov 2026. But a worker holding a
screenshot cannot easily tell whether the notice they got meets the Act. They also may not
know that deadlines may already be running from the moment of the block. A union caseworker
can tell, but needs the evidence organised, dated and preserved first.

## What Hakku does

**AI extracts. The rider verifies. Code checks the mechanical rules. A caseworker judges the
rest and approves.** Filing happens outside Hakku, through the platform's own channel.

1. **The caseworker sends a link.** No app to install, no login for the rider. The link
   works for one case and expires in 3 days.
2. **The rider gives consent, in their language** (Telugu, Hindi or English), authorises the
   union, answers five short questions, and uploads screenshots and a voice note. Each file is
   hashed on the phone, uploaded straight to storage, hashed again and locked on arrival.
3. **Hakku reads the files.** A model fills a fixed form for each screenshot. Code checks
   every value and masks customers' phone numbers. The rider then sees each suggested fact
   beside the screenshot it came from, and confirms or corrects it. Only confirmed facts go further.
4. **A deterministic rule engine** checks what can be checked mechanically: was there written
   notice, were there 7 days before the block, were reasons given within the time the Rules
   set, was the notice in a language the rider reads. It computes the deadlines on a
   working-day calendar. Results are worded as "found" or "not found in the material
   provided". Hakku never says a platform broke the law. A ground the platform claims (fraud,
   a threat to a customer) is shown as *claimed*, never as established.
5. **The complaint packet** is filled from a fixed English template. A model only translates
   it. A verifier rejects any translation that changes a date, time, number or provision.
6. **The caseworker decides.** They verify the rider's identity, record their own view on the
   questions code cannot answer (is the reason specific? was there a fair enquiry? did a
   person approve an automated block?), and approve. The case becomes **Ready for filing**,
   not "Filed". It is marked filed only when the caseworker records the acknowledgement
   reference and date. Hakku then computes the deadlines that run from filing and schedules
   reminders.

Every step is an entry in a hash-chained case history, and the console shows whether the chain
is intact.

## Built on AWS (ap-south-1)

Storage and compute are in ap-south-1. Model requests go to the Amazon Bedrock Mantle endpoint
in ap-south-1; no cross-Region inference profile is used.

| Need | AWS |
|---|---|
| Rider and caseworker web app, judges' replay | Amplify Hosting; Amazon Cognito (caseworker group) |
| API | API Gateway HTTP API + Lambda (Python 3.13, arm64), AWS SAM |
| Case pipeline with two human pauses | Step Functions Standard (`waitForTaskToken`: rider confirms, caseworker approves) |
| Evidence that cannot be quietly changed | S3 versioning + Object Lock + SSE-KMS; SHA-256 per file; EventBridge seals each upload |
| Reading screenshots and PDFs | Amazon Bedrock Mantle Chat Completions (Qwen3 VL 235B), forced tool call with a strict schema; PDF pages rendered to images in Lambda |
| Voice notes | Amazon Transcribe batch (te-IN, hi-IN, en-IN) |
| Deadline reminders | EventBridge Scheduler one-time schedules -> Lambda (-> SES to verified addresses) |
| Case data and history | DynamoDB single table, hash-chained events written transactionally |
| Keys, logs, permissions, deployment | AWS KMS, CloudWatch Logs (3-day retention), one least-privilege IAM role per function, AWS SAM / CloudFormation (69 resources) |

## Verified live on AWS (19 to 20 Dec 2026, synthetic data only)

- The stack deployed cleanly (69 resources). The API refuses calls without sign-in (401), and
  CORS answers only the Amplify origin.
- A synthetic case ran end to end through the deployed system: rider consent and answers,
  upload to S3 (sealed with Object Lock), submit, Step Functions, evidence read by Qwen3 VL on
  Bedrock Mantle from the Lambda's own IAM role (one call, about 2,200 tokens, 3.2 s), rider
  confirmation, the rule engine, the English packet (verified) and the pause for the caseworker.
- The live runs found two real bugs in the Telugu translation. Both times the verifier caught
  them and rejected the Telugu packet; the English packet stood, as designed.
  1. The model translated the words inside placeholders such as `[Caseworker name]`.
  2. After that was fixed and redeployed, the model wrote dates in Telugu order, for example
     "18 Dec 2026" as "2026 డిసెంబర్ 18", so the dates no longer matched the English.

  Placeholders, dates, times and provisions are now all sent to the model as codes and the
  exact English text is put back, with regression tests that reproduce both failures. The
  verifier itself was not loosened. After redeploying, a third synthetic case passed: the
  Telugu packet is verified, written in Telugu, with "18 Dec 2026" and "21:40" exactly as in
  the English.
- The caseworker console signs in through Cognito; `/replay` and the rider link pages load in
  a headless browser with no errors.

## What is verified, and what is not

- The Act was read directly. **The Rules (G.O.Ms.No.18) have not been read yet.** Every
  Rule-level value in the rule pack is flagged `verify` and shown in the app and the packet as
  "check citation against G.O.Ms.No.18".
- The holiday calendar lists national holidays and Telangana Formation Day only, and is marked
  unverified. Deadlines say so.
- The Welfare Board, Grievance Redressal Officer and Appellate Authority were not visibly
  operational as of Dec 2026, so those routes are shown as information only.
- Hakku cannot see the platform's side, and a hash proves a file is unchanged since upload,
  not that it is authentic.
- All demo cases are synthetic and labelled "SYNTHETIC CASE: dramatised". Hakku is not used
  by any union today.

## Testing and evaluation

- 424 Python tests: the rule engine's mechanics, calendars, the status machine, intake
  security (wrong links, consent before upload, file-signature checks, locked objects), the
  whole pipeline on moto with Bedrock faked, the packet verifier, caseworker approval and
  filing, reminders. Web: unit tests plus headless-browser walkthroughs of every rider and
  caseworker screen.
- An evaluation set of 18 synthetic screenshots in Telugu, Hindi and English, with edge cases:
  a hidden instruction to the model, a customer's phone number, an earnings screen.
  **TODO: run `eval/run_eval.py` against the deployed model and paste the summary here.**

## Try it

- Replay a synthetic case, no login: https://main.dlk4dr37e4chv.amplifyapp.com/replay
- The live app: https://main.dlk4dr37e4chv.amplifyapp.com (riders need a link from a caseworker;
  the caseworker console at `/cw` needs an account)
- Code: https://github.com/ashuthoshreddy10/hakku
- Video: **TODO**

## AI tools used

- **Claude Code (Anthropic)**: wrote most of the code, tests, infrastructure template, the
  evaluation set and these docs, working from the team's research and handoff documents.
- **Amazon Bedrock model inside the product** (Qwen3 VL 235B through Bedrock Mantle):
  reads screenshots and PDF pages into suggested facts and translates the English packet.
  It makes no decisions.
- **TODO:** list every other AI tool the team used (research, review, translation checks, video).

Built during the event window (from 17 Dec 2026, 08:00 IST); the commit history shows it.
