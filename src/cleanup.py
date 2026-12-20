"""Results-day self-destruct.

Fired once by EventBridge Scheduler at the expiry time. Removes everything this
hackathon created in AWS: bucket contents, the deploy bucket, the OpenAI key in
SSM, the deployer IAM user and its keys, and finally this whole stack (which
takes the app, the table, the buckets, the log groups, the roles and the
schedule with it).

Invoke with {"dry_run": true} to list what would be removed without removing it.
"""
import os
import time

import boto3

STACK = os.environ["STACK"]
BUCKETS = [os.environ["BUCKET"], os.environ["ARTIFACTS"]]
PARAM = os.environ["OPENAI_PARAM"]
USER = os.environ["DEPLOY_USER"]


def handler(event, _context):
    dry = bool((event or {}).get("dry_run"))
    log = []
    s3 = boto3.resource("s3")
    iam = boto3.client("iam")

    for name in BUCKETS:
        try:
            b = s3.Bucket(name)
            n = sum(1 for _ in b.object_versions.all())
            log.append(f"bucket {name}: {n} object versions")
            if not dry:
                b.object_versions.delete()
                b.objects.all().delete()
                if name == os.environ["ARTIFACTS"]:  # not part of the stack
                    b.delete()
        except Exception as e:
            log.append(f"bucket {name}: {type(e).__name__} {e}")

    try:
        log.append("vocabulary fireside-ta")
        if not dry:
            boto3.client("transcribe").delete_vocabulary(VocabularyName="fireside-ta")
    except Exception as e:
        log.append(f"vocabulary: {type(e).__name__}")

    for lang in ("ta", "hi"):  # Translate custom terminologies the app imported
        try:
            log.append(f"terminology fireside-{lang}")
            if not dry:
                boto3.client("translate").delete_terminology(Name=f"fireside-{lang}")
        except Exception as e:
            log.append(f"terminology fireside-{lang}: {type(e).__name__}")

    try:
        log.append(f"param {PARAM}")
        if not dry:
            boto3.client("ssm").delete_parameter(Name=PARAM)
    except Exception as e:
        log.append(f"param: {type(e).__name__}")

    try:
        keys = iam.list_access_keys(UserName=USER)["AccessKeyMetadata"]
        policies = iam.list_user_policies(UserName=USER)["PolicyNames"]
        log.append(f"user {USER}: {len(keys)} keys, policies {policies}")
        if not dry:
            for k in keys:
                iam.delete_access_key(UserName=USER, AccessKeyId=k["AccessKeyId"])
            for p in policies:
                iam.delete_user_policy(UserName=USER, PolicyName=p)
            iam.delete_user(UserName=USER)
    except Exception as e:
        log.append(f"user: {type(e).__name__} {e}")

    log.append(f"stack {STACK}")
    if not dry:
        cfn = boto3.client("cloudformation")
        cfn.delete_stack(StackName=STACK)
        # This role is retained by the stack (it runs the deletion, so it can't delete itself
        # mid-way). Wait for the stack to finish, then strip the role of every permission.
        deadline = time.time() + 780
        status = "?"
        while time.time() < deadline:
            try:
                status = cfn.describe_stacks(StackName=STACK)["Stacks"][0]["StackStatus"]
            except Exception:
                status = "DELETE_COMPLETE"  # a deleted stack is no longer described by name
            if status in ("DELETE_COMPLETE", "DELETE_FAILED"):
                break
            time.sleep(10)
        log.append(f"stack status: {status}")
        print("\n".join(log), flush=True)
        role = os.environ["CLEANUP_ROLE"]
        for p in iam.list_role_policies(RoleName=role)["PolicyNames"]:
            iam.delete_role_policy(RoleName=role, PolicyName=p)  # last call this role can make
        return {"dry_run": False, "log": log}

    print("\n".join(log))
    return {"dry_run": dry, "log": log}
