# Video script (target 2:55, hard limit under 3:00)

English narration. Srinu speaks Telugu with English subtitles. Every case is synthetic: keep
"SYNTHETIC CASE: dramatised" visible whenever case data is on screen. AWS must be visible
(1:15 to 1:45). Record at 1280x800 (console) and a phone-sized window (rider).

| Time | On screen | Narration / subtitle |
|---|---|---|
| 0:00-0:15 | Dramatised: a foggy winter night, New Year's Eve rush, phone shows the block message (`eval/images/en-01.png` style, fictional app name). Caption: SYNTHETIC CASE: dramatised | *Srinu (Telugu, subtitled):* "Dec 31, 9:40 at night. New Year's Eve, the one night I can earn. My ID is blocked. 'Multiple customer complaints.' That's all it says." |
| 0:15-0:30 | Three sourced cards: Act 21 of 2026 in force from 2 June 2026 (as reported; G.O.Ms.No.7), covers registered workers. Rules G.O.Ms.No.18, 14 Nov 2026. Exploratory survey, 60 workers, Dec 2025: 45% had a block or suspension; among those, only 52% got a reason. | "Telangana's new law gives registered gig workers rights when this happens. But a screenshot doesn't tell you whether those rights were met, or that a clock may already be running." |
| 0:30-0:45 | Rider app in Telugu: language, consent and union authorisation, "Any earlier warning?" -> No, upload the screenshot + record a voice note; files turn "locked ✓" | "Srinu's union sends him a link. No app, no login. He consents, answers five questions, and adds his evidence. Each file is fingerprinted and locked on arrival." |
| 0:45-1:15 | **Key moment.** Confirm screen: suggested facts beside the screenshot; Srinu corrects the block time to 21:45. Then the console: "At least 7 days between notice and block: *not found in the material provided*" (amber), judgment items "for caseworker", deadlines 8 Jan 2027 and 30 Jan 2027 with "check citation" | "AI only suggests. Srinu confirms every fact. Then plain code checks the law's mechanical rules. No seven-day notice in what he provided. And the deadlines: he has until 8 January to file. The things code can't judge go to a person." |
| 1:15-1:45 | AWS console, quick cuts: Step Functions graph paused at WaitForCaseworkerApproval; Bedrock (model access / invocation log); Transcribe job (te-IN); S3 object version with Object Lock retention + its SHA-256; EventBridge Scheduler schedule; DynamoDB items with `hash` / `prev_hash` | "Under the hood, storage and compute in AWS Mumbai: Step Functions pauses twice, for the rider and for the caseworker. Bedrock reads, Transcribe listens, S3 Object Lock keeps evidence unaltered, Scheduler sets the reminders, and every step is chained in DynamoDB." |
| 1:45-2:20 | Caseworker console: identity check ("simulated" label), a view on each judgment item, Approve -> **Ready for filing**. Record acknowledgement (reference, dates) -> **Filed (acknowledgement recorded)**; post-filing deadlines appear; a demo reminder fires | "The caseworker verifies it's really Srinu, records their own judgment, and approves. Hakku says 'ready for filing', never 'filed', until the platform's acknowledgement is recorded. Then the next deadlines start, with reminders." |
| 2:20-2:35 | Hindi rider screen (5 s). Evaluation table from `eval/results/*.md` | "It works in Hindi too. On our 18-image test set, it read **TODO: n%** of fields correctly. Every miss is shown to the rider and caseworker to catch." |
| 2:35-2:55 | Plain text: what isn't verified yet (Rules text, holiday lists), not legal advice, synthetic data, judges' replay link | "We haven't yet read the Rules text, so every Rule-level citation is flagged for checking. Hakku is not legal advice, and a person approves every case. This winter, Hakku keeps the law's clock in view, so a block doesn't end in silence." |

## Before recording

1. Done: deployed, caseworker created, synthetic cases run end to end (see docs/WRITEUP.md,
   "Verified live on AWS"). Record the AWS console shots from those executions and objects.
2. Run `python eval/run_eval.py --model ...` and fill in the 2:20 number. If it has not run,
   cut that line rather than estimate.
3. Have a fluent Telugu speaker check the subtitles and the on-screen Telugu strings.
4. Check the final cut is under 3:00 and plays signed out (YouTube unlisted).
5. If the recording computer has animations turned off (Windows: Accessibility -> Visual
   effects -> Animation effects), the site starts still: click **Turn snow on** at the top
   left of the landing page first.

## Never say

"illegal", "violation", "the platform broke the law", "the union uses Hakku", "December
spike", or "everything runs in Mumbai" (say: storage, compute and the Bedrock model endpoint
are in ap-south-1).
