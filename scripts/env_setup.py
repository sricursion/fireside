"""Read .env, write an AWS profile called 'winter', store the OpenAI key in SSM,
and check every AWS service the app needs. Prints no secret values.

  .\.venv\Scripts\python.exe scripts\env_setup.py
"""
import configparser
import os
import pathlib

import boto3

ROOT = pathlib.Path(__file__).resolve().parent.parent
env = {}
for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")

key, secret = env.get("AWS_ACCESS_KEY_ID"), env.get("AWS_SECRET_ACCESS_KEY")
region = env.get("AWS_REGION") or "ap-south-1"
if not key or not secret:
    raise SystemExit("AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are empty in .env")

aws_dir = pathlib.Path.home() / ".aws"
aws_dir.mkdir(exist_ok=True)
for name, section, values in [
    ("credentials", "winter", {"aws_access_key_id": key, "aws_secret_access_key": secret}),
    ("config", "profile winter", {"region": region, "output": "json"}),
]:
    path = aws_dir / name
    cp = configparser.RawConfigParser()
    cp.read(path)
    cp[section] = values
    with open(path, "w") as f:
        cp.write(f)
print("wrote AWS profile 'winter' (region", region + ")")

s = boto3.Session(profile_name="winter", region_name=region)
print("signed in as:", s.client("sts").get_caller_identity()["Arn"].split(":")[-1])

if env.get("OPENAI_API_KEY"):
    s.client("ssm").put_parameter(Name="/fireside/openai-key", Value=env["OPENAI_API_KEY"],
                                  Type="SecureString", Overwrite=True)
    print("stored OpenAI key in SSM /fireside/openai-key")
else:
    print("no OPENAI_API_KEY: Tamil, Kannada and Marathi will be text only")


def check(name, fn):
    try:
        fn()
        print(f"  ok    {name}")
    except Exception as e:
        print(f"  FAIL  {name}: {str(e)[:160]}")


print("checking services:")
check("Translate (en->ta)", lambda: s.client("translate").translate_text(Text="Happy Pongal", SourceLanguageCode="en", TargetLanguageCode="ta"))
check("Polly (Kajal hi-IN)", lambda: s.client("polly").synthesize_speech(Text="नमस्ते", VoiceId="Kajal", Engine="neural", LanguageCode="hi-IN", OutputFormat="mp3"))
check("Transcribe", lambda: s.client("transcribe").list_transcription_jobs(MaxResults=1))
check("S3", lambda: s.client("s3").list_buckets())
check("DynamoDB", lambda: s.client("dynamodb").list_tables(Limit=1))
check("CloudFormation", lambda: s.client("cloudformation").list_stacks())
check("Lambda", lambda: s.client("lambda").list_functions(MaxItems=1))
