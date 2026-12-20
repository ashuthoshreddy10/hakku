# Deploying Hakku (ap-south-1)

What this deploys: the rider and caseworker APIs, seal-on-arrival with Object Lock, the
hash-chained event log, and the Step Functions pipeline (Bedrock Mantle evidence reading,
Transcribe, rider confirmation, rule engine, packet + verifier, caseworker approval,
EventBridge Scheduler reminders). Nothing in it files a complaint.

## 1. Tools and credentials

- Python 3.13, [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Node 22.
- Credentials for the AWS account, with rights to create CloudFormation stacks, IAM roles,
  Lambda, API Gateway, DynamoDB, S3, KMS, Cognito, Step Functions, EventBridge and
  EventBridge Scheduler. Prefer short-lived credentials (IAM Identity Center or
  `aws sts get-session-token`) over long-lived access keys.

- Amazon Bedrock Mantle inference in ap-south-1 for the model named by the `ExtractModelId`
  and `DraftModelId` parameters (default `qwen.qwen3-vl-235b-a22b-instruct`, called in-Region
  at `https://bedrock-mantle.ap-south-1.api.aws/v1/chat/completions`). The Lambdas sign each
  request with SigV4 (service `bedrock-mantle`) using their execution roles; no API key is
  created or stored. The roles may only call `bedrock-mantle:CreateInference` on this
  account's Mantle projects in this Region, for the configured model ids
  (`bedrock-mantle:Model` condition). `FallbackModelId` is empty by default: set it only to a
  second Mantle model you have tested in this account. Check that your credits cover Bedrock
  usage of this model before a long run. Without a working model the pipeline still runs:
  files fall back to manual entry by the rider and the English packet stands without a
  translation.
- PDFs are rendered to page images inside the extract Lambda (pypdfium2 and Pillow in the
  core layer, both permissively licensed). At most `PDF_MAX_PAGES` pages (5) at 150 dpi,
  longest side 1600 px; a longer, encrypted or damaged PDF is not read and goes to manual
  entry with the reason. Limits are environment variables on the extract function.
- Before real (not synthetic) evidence is sent, check Bedrock Mantle's account-level data
  retention setting for this account (the IAM reference lists it as
  `bedrock-mantle:GetAccountDataRetention` / `PutAccountDataRetention`). The deployed roles
  cannot read or change it.

Check you are in the right account:

```bash
aws sts get-caller-identity
```

## 2. Backend

```bash
sam build
```

```bash
sam deploy
```

`samconfig.toml` deploys stack `hakku-demo` to ap-south-1 with `Stage=demo` and asks you to
confirm the change set. Note the outputs: `ApiUrl`, `UserPoolId`, `UserPoolClientId`,
`EvidenceBucketName`, `CasesTableName`.

Functions are named `hakku-<stage>-<step>` (for example `hakku-demo-extract`), each with its own
log group `/aws/lambda/hakku-<stage>-<step>` created first, kept 3 days and deleted with the
stack. Only one stack per stage can exist in an account and Region.

If you created a change set from an older version of the template, do not execute it: delete
it and run `sam deploy` again, which creates a fresh one.

```bash
aws cloudformation delete-change-set --stack-name hakku-demo --change-set-name <old change set name> --region ap-south-1
```

Optional reminder e-mails: SES in ap-south-1 is in sandbox mode, so verify both addresses
first, then add `ReminderEmail=<caseworker address> SesFrom=<verified sender>` to the
parameter overrides. Without them, reminders are still recorded on the case and shown in
the console.

## 3. A caseworker login

```bash
aws cognito-idp admin-create-user --region ap-south-1 --user-pool-id <UserPoolId> --username <email> --user-attributes Name=email,Value=<email> Name=email_verified,Value=true --message-action SUPPRESS
```

Set the password yourself (12+ characters with upper case, lower case and a number), so no
invitation e-mail is needed:

```bash
aws cognito-idp admin-set-user-password --region ap-south-1 --user-pool-id <UserPoolId> --username <email> --password '<password>' --permanent
```

```bash
aws cognito-idp admin-add-user-to-group --region ap-south-1 --user-pool-id <UserPoolId> --username <email> --group-name caseworker
```

## 4. Frontend on Amplify Hosting

The demo uses a **manual deployment** (no GitHub connection, so no token is needed).

1. Create the app and its branch once:

```bash
aws amplify create-app --region ap-south-1 --name hakku-demo --platform WEB
```

```bash
aws amplify create-branch --region ap-south-1 --app-id <appId> --branch-name main --stage PRODUCTION --no-enable-auto-build
```

2. Add the rewrite rule (Amplify console -> Hosting -> Rewrites and redirects): source
   `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>`,
   target `/index.html`, type `200 (Rewrite)`. A manual deployment ignores `amplify.yml`, so
   also copy its four security headers into Hosting -> Custom headers.
3. Build with the stack's outputs (in `web/`), then zip the **contents** of `dist`, so
   `index.html` sits at the root of the zip:

```bash
VITE_API_URL=<ApiUrl> VITE_USER_POOL_ID=<UserPoolId> VITE_USER_POOL_CLIENT_ID=<UserPoolClientId> npm run build
```

4. Upload and release it. `create-deployment` returns a `jobId` and a short-lived
   `zipUploadUrl`; PUT the zip to that URL, then start the job:

```bash
aws amplify create-deployment --region ap-south-1 --app-id <appId> --branch-name main
```

```bash
curl -X PUT -H "Content-Type: application/zip" --upload-file site.zip "<zipUploadUrl>"
```

```bash
aws amplify start-deployment --region ap-south-1 --app-id <appId> --branch-name main --job-id <jobId>
```

   (With a GitHub-connected app instead, Amplify builds from `amplify.yml`, app root `web`,
   using the same three `VITE_` variables as environment variables.)
5. Once it has a URL, lock the API and the upload bucket to it. Command-line overrides
   replace the ones in `samconfig.toml`, so repeat all of them:

```bash
sam deploy --parameter-overrides Stage=demo ObjectLockMode=COMPLIANCE ObjectLockDays=1 AppUrl=https://main.<id>.amplifyapp.com AllowedOrigin=https://main.<id>.amplifyapp.com
```

## 5. Try it

Open `https://main.<id>.amplifyapp.com/cw`, sign in (the first sign-in asks for a new
password), and create a case. The rider link is shown once. (Or from the command line:
`python scripts/new_case.py --stack hakku-demo --label "Srinu demo" --app-url ...`.)

Open the link on a phone: consent, questions, uploads, "Send to union". After the files are
read, the rider checks each suggested fact and confirms. The case then appears in the
console for review: identity check, a view on each judgment item, approve (ready for
filing), and, after you file outside Hakku, record the acknowledgement. Synthetic cases get
a demo reminder about two minutes after approval. Then check:

- S3 console -> evidence bucket -> `cases/<case>/evidence/...` -> a version shows
  Object Lock retention (compliance, 1 day).
- DynamoDB -> cases table -> items `CASE#<case>`: `EVIDENCE#...` with `sha256`,
  `EVENT#000001...` with `hash` and `prev_hash`.
- Step Functions -> the execution named `<case>-1` after "Send to union": it pauses at
  `WaitForRiderConfirmation` and `WaitForCaseworkerApproval`.
- EventBridge Scheduler -> schedule group `hakku-deadlines-demo` after approval.

## Teardown

Do this after the video, so nothing keeps billing. The judges' replay at `/replay` needs no
backend; keep the Amplify app only if you want that page online (step 7).

What survives `sam delete` of the main stack, and is handled below: the evidence bucket
(retained on purpose), the SAM artifact bucket and its stack, the Amplify app, the KMS key's
waiting period, any log group Lambda created outside the stack, and your deploy credentials.

**1. Wait for the evidence lock to end.** Evidence versions are locked in compliance mode for
1 day after sealing. Nobody, not even the root user, can delete them earlier. Check a recent
version's "Retain until" date in the S3 console.

**2. Empty the evidence bucket**, including every object version and delete marker. S3 console
-> Buckets -> the `EvidenceBucketName` output -> **Empty** -> type `permanently delete`. The
button removes all versions and delete markers. From a terminal instead (needs Python with
boto3, as installed for the evaluation):

```bash
python3 -c "import boto3; boto3.resource('s3', region_name='ap-south-1').Bucket('<EvidenceBucketName>').object_versions.delete()"
```

If anything is still locked, S3 refuses those versions: wait and run it again. If you skip
this, the bucket's lifecycle rule still deletes the files within about 8 days, but the empty
delete markers stay until you empty the bucket, and a bucket with markers cannot be deleted.

**3. Delete the stack.**

```bash
sam delete --stack-name hakku-demo --region ap-south-1
```

This deletes the API, functions, their 14 log groups, the table, Cognito user pool, state
machine, schedule group (and every reminder schedule in it), IAM roles, and schedules the
KMS key for deletion. The evidence bucket is retained by design.

**4. Delete the evidence bucket** once it is empty:

```bash
aws s3api delete-bucket --bucket <EvidenceBucketName> --region ap-south-1
```

**5. KMS key.** CloudFormation schedules the key for deletion with a 30-day waiting period;
it is deleted automatically at the end. Check its state (Pending deletion) in KMS -> Customer
managed keys. See the KMS pricing page for how the waiting period is billed; the key costs
about $1 a month at most.

**6. Leftover log groups.** The stack deletes the log groups it created. Check for any made
outside it (for example by an earlier deploy attempt) and delete them:

```bash
aws logs describe-log-groups --log-group-name-prefix /aws/lambda/hakku- --region ap-south-1 --query "logGroups[].logGroupName"
```

```bash
aws logs delete-log-group --log-group-name <name> --region ap-south-1
```

**7. Amplify app.** Amplify console -> the app -> App settings -> General settings -> **Delete
app** (or `aws amplify delete-app --app-id <app id> --region ap-south-1`). Skip this only if
you keep `/replay` online; hosting a static site of this size costs cents a month.

**8. SAM artifact bucket and stack.** `sam deploy` created a stack named
`aws-sam-cli-managed-default` with a versioned bucket holding the uploaded code. Find the
bucket, empty it (console **Empty**, or the Python line in step 2 with its name), then delete
the stack:

```bash
aws cloudformation describe-stack-resources --stack-name aws-sam-cli-managed-default --region ap-south-1 --query "StackResources[?ResourceType=='AWS::S3::Bucket'].PhysicalResourceId"
```

```bash
aws cloudformation delete-stack --stack-name aws-sam-cli-managed-default --region ap-south-1
```

**9. Other leftovers (free, optional):** finished Step Functions executions and failed
Transcribe job records expire on their own; verified SES identities (if you set reminder
e-mails) can be removed in SES -> Identities; Bedrock Mantle inference creates no resource
to delete.

**10. Deploy credentials.** Sign out of the browser-based CLI session (`aws logout --profile
hakku` on CLI versions that have it) or remove the `hakku` profile from `~/.aws/config` and
`~/.aws/credentials`. If you created an IAM user or access key for the deploy, delete the key
(IAM -> Users -> Security credentials) or the whole user.

**11. Check.** The next day, look at Billing -> Bills and Cost Explorer for ap-south-1, and
Resource Groups -> Tag Editor (Region ap-south-1, all resource types) for anything left.
