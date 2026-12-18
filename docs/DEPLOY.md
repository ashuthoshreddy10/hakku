# Deploying Hakku (ap-south-1)

What this deploys: the rider and caseworker APIs, seal-on-arrival with Object Lock, the
hash-chained event log, and the Step Functions pipeline (Bedrock evidence reading,
Transcribe, rider confirmation, rule engine, packet + verifier, caseworker approval,
EventBridge Scheduler reminders). Nothing in it files a complaint.

## 1. Tools and credentials

- Python 3.13, [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Node 22.
- Credentials for the AWS account, with rights to create CloudFormation stacks, IAM roles,
  Lambda, API Gateway, DynamoDB, S3, KMS, Cognito, Step Functions, EventBridge and
  EventBridge Scheduler. Prefer short-lived credentials (IAM Identity Center or
  `aws sts get-session-token`) over long-lived access keys.

- Bedrock model access in ap-south-1 for the models named by the `ExtractModelId`,
  `FallbackModelId` and `DraftModelId` parameters. Bedrock console -> Model access. The
  defaults are Amazon Nova (Pro for reading and translating, Lite as fallback) through the
  Asia Pacific (`apac.`) cross-Region inference profiles. Nova is billed as Amazon Bedrock,
  so promotional credits cover it; Anthropic models on Bedrock are billed through AWS
  Marketplace and usually are not covered. **Confirm the exact IDs in the console**
  (Bedrock -> Cross-Region inference) and pass the real ones as parameter overrides if they
  differ. If an India (`in.`) profile is offered for the model, prefer it and you may then
  say "inference stays within India"; with `apac.` requests can be served in other
  Asia Pacific Regions, so keep the docs' current wording. Without model
  access the pipeline still runs: files fall back to manual entry by the rider and the
  English packet stands without a translation.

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

1. Amplify console (ap-south-1) -> Create new app -> GitHub -> this repo, branch `main`.
   Amplify reads `amplify.yml` (app root `web`); confirm the monorepo root is `web`.
2. Environment variables: `VITE_API_URL` = the `ApiUrl` output, `VITE_USER_POOL_ID` =
   `UserPoolId`, `VITE_USER_POOL_CLIENT_ID` = `UserPoolClientId`.
3. Rewrites and redirects -> add: source
   `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>`,
   target `/index.html`, type `200 (Rewrite)`.
4. Once it has a URL, lock the API and the upload bucket to it. Command-line overrides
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

Evidence versions locked in compliance mode cannot be deleted by anyone until their
retention ends (1 day in the demo). The bucket is retained when the stack is deleted;
empty and delete it after retention has passed.
