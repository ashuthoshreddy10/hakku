# Deploying Hakku (ap-south-1)

What this deploys today: the intake backend (rider API, caseworker API, seal-on-arrival,
event chain) and the Step Functions pipeline, whose extraction, transcription, drafting
and scheduling steps are still stubs. Bedrock and SES are not called yet, so model access
is not needed for this deploy.

## 1. Tools and credentials

- Python 3.13, [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Node 22.
- Credentials for the AWS account, with rights to create CloudFormation stacks, IAM roles,
  Lambda, API Gateway, DynamoDB, S3, KMS, Cognito, Step Functions, EventBridge and
  EventBridge Scheduler. Prefer short-lived credentials (IAM Identity Center or
  `aws sts get-session-token`) over long-lived access keys.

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

## 3. A caseworker login (for the console, once built)

```bash
aws cognito-idp admin-create-user --region ap-south-1 --user-pool-id <UserPoolId> --username <email>
```

```bash
aws cognito-idp admin-add-user-to-group --region ap-south-1 --user-pool-id <UserPoolId> --username <email> --group-name caseworker
```

## 4. Frontend on Amplify Hosting

1. Amplify console (ap-south-1) -> Create new app -> GitHub -> this repo, branch `main`.
   Amplify reads `amplify.yml` (app root `web`); confirm the monorepo root is `web`.
2. Environment variable: `VITE_API_URL` = the `ApiUrl` output.
3. Rewrites and redirects -> add: source
   `</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>`,
   target `/index.html`, type `200 (Rewrite)`.
4. Once it has a URL, lock the API and the upload bucket to it. Command-line overrides
   replace the ones in `samconfig.toml`, so repeat all of them:

```bash
sam deploy --parameter-overrides Stage=demo ObjectLockMode=COMPLIANCE ObjectLockDays=1 AppUrl=https://main.<id>.amplifyapp.com AllowedOrigin=https://main.<id>.amplifyapp.com
```

## 5. Try it

The caseworker console is not built yet; create a synthetic case from the command line:

```bash
python scripts/new_case.py --stack hakku-demo --label "Srinu demo" --app-url https://main.<id>.amplifyapp.com
```

Open the printed link on a phone, go through consent, questions and uploads. Then check:

- S3 console -> evidence bucket -> `cases/<case>/evidence/...` -> a version shows
  Object Lock retention (compliance, 1 day).
- DynamoDB -> cases table -> items `CASE#<case>`: `EVIDENCE#...` with `sha256`,
  `EVENT#000001...` with `hash` and `prev_hash`.
- Step Functions -> the execution named `<case>-1` after "Send to union".

## Teardown

Evidence versions locked in compliance mode cannot be deleted by anyone until their
retention ends (1 day in the demo). The bucket is retained when the stack is deleted;
empty and delete it after retention has passed.
