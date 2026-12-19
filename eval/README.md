# Evidence-reading evaluation

18 synthetic platform messages (4 English, 6 Telugu, 5 Hindi, 3 edge cases), rendered as
phone screenshots in `images/` and labelled in `notices.yaml`. App names are fictional and
every image says `SYNTHETIC CASE: dramatised`. The Telugu and Hindi texts are drafts; have a
fluent speaker check them before quoting results.

Edge cases: an instruction to the model hidden in the message, a customer's phone number and
e-mail in the reason, and an earnings screenshot that is not a notice at all. Date formats
vary (`04/01/2027` is 4 January), and one Telugu message shows no year.

```bash
python eval/render.py
```

```bash
python eval/run_eval.py --dry-run
```

```bash
python eval/run_eval.py --model qwen.qwen3-vl-235b-a22b-instruct --region ap-south-1 --profile hakku
```

Each image is one paid Bedrock Mantle request (roughly 2,000 to 3,000 tokens with this schema),
signed with the named local profile. Use `--only <id> ...` to run a few first.

The run uses the production prompt, tool schema and validation, so it measures what riders
will see as suggestions. Results go to `results/` as JSON and a Markdown table: per-field and
per-language accuracy plus the critical failures (wrong dates, a fraud/threat ground recorded
or missed, an unflagged instruction, contact details surviving masking).

No result has been recorded yet.
