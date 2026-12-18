"""Create a synthetic demo case directly in DynamoDB and print the rider link.

Stands in for the caseworker console until it is built. Needs AWS credentials for the
account the stack is deployed in.

    python scripts/new_case.py --stack hakku-demo --label "Srinu demo"
"""
import argparse
import sys
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "layers" / "hakku_core"))
from hakku_store.cases import new_case  # noqa: E402
from hakku_store.store import Store  # noqa: E402


def outputs(stack: str, region: str) -> dict:
    cf = boto3.client("cloudformation", region_name=region)
    out = cf.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])
    return {o["OutputKey"]: o["OutputValue"] for o in out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", default="hakku-demo")
    ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--label", default="")
    ap.add_argument("--app-url", default="", help="Amplify app URL; defaults to http://localhost:5173")
    a = ap.parse_args()
    out = outputs(a.stack, a.region)
    store = Store(out["CasesTableName"], resource=boto3.resource("dynamodb", region_name=a.region))
    case = new_case(store, created_by="admin:script", synthetic=True, label=a.label,
                    app_url=a.app_url or "http://localhost:5173")
    print(f"case:  {case['case_id']}  (SYNTHETIC, expires with its link on {case['link_expires_at']})")
    print(f"rider link (shown once): {case['rider_link']}")


if __name__ == "__main__":
    main()
