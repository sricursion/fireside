"""Store the OpenAI key in SSM Parameter Store as a SecureString.

Run it yourself; the key is typed into a hidden prompt and never printed.
  python scripts/put_openai_key.py --profile winter --region ap-south-1
"""
import argparse
import getpass

import boto3

p = argparse.ArgumentParser()
p.add_argument("--profile", default=None)
p.add_argument("--region", default="ap-south-1")
p.add_argument("--name", default="/fireside/openai-key")
a = p.parse_args()

key = getpass.getpass("OpenAI API key (hidden): ").strip()
if not key:
    raise SystemExit("no key entered")
ssm = boto3.Session(profile_name=a.profile, region_name=a.region).client("ssm")
ssm.put_parameter(Name=a.name, Value=key, Type="SecureString", Overwrite=True)
print("stored", a.name, "- length", len(key))
