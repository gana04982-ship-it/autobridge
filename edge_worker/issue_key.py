"""
Helper CLI for Ganesh to mint a 1-time AutoBridgeLabs license key for any customer
after billing/invoice confirmation, using the local .edge_secrets.local.json secret.
"""

import argparse
import json
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRETS_PATH = os.path.join(ROOT, ".edge_secrets.local.json")
DEFAULT_ORIGIN = os.environ.get(
    "AUTOBRIDGE_API_ORIGIN",
    "https://autobridge-edge.gana04982-ship-it.workers.dev",
).rstrip("/")


def main():
    parser = argparse.ArgumentParser(description="Issue 1-time AutoBridgeLabs customer key")
    parser.add_argument("--customer", required=True)
    parser.add_argument("--plant", default="PLANT-01")
    parser.add_argument("--plan", default="Production Firewall")
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--docks", type=int, default=10)
    parser.add_argument("--endpoint", default=DEFAULT_ORIGIN)
    args = parser.parse_args()

    secrets = json.load(open(SECRETS_PATH, encoding="utf-8"))
    req = urllib.request.Request(
        f"{args.endpoint.rstrip('/')}/api/billing/issue",
        data=json.dumps({
            "customer_id": args.customer,
            "plant_code": args.plant,
            "plan": args.plan,
            "valid_days": args.days,
            "allowed_docks": args.docks,
        }).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {secrets['billing_issue_secret']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    print("ONE-TIME PRIVATE LICENSE KEY (give directly to customer):")
    print(data["key"])


if __name__ == "__main__":
    main()
