"""Build Linux x86_64 Python 3.12 Lambda ZIP on Windows; deploy explicitly."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]
NAME = "afl-template-image-editor"
ROLE = "AFLTemplateImageToolRole"


def build():
    stage = ROOT / "build" / "image-editor"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    subprocess.run([sys.executable, "-m", "pip", "install",
                    "--platform", "manylinux2014_x86_64",
                    "--implementation", "cp", "--python-version", "3.12",
                    "--abi", "cp312", "--only-binary=:all:",
                    "--target", str(stage), "-r",
                    str(ROOT / "lambda/image_editor/requirements.txt")], check=True)
    shutil.copy2(ROOT / "lambda/image_editor/handler.py", stage / "handler.py")
    (stage / "tools").mkdir(exist_ok=True)
    for name in ("__init__.py", "s3_storage.py", "openai_editor.py", "scenario_config.py"):
        shutil.copy2(ROOT / "tools" / name, stage / "tools" / name)
    dest = ROOT / "dist" / "image-editor.zip"
    dest.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in stage.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                z.write(p, p.relative_to(stage))
    print(f"Built {dest} ({dest.stat().st_size:,} bytes)")
    return dest


def deploy(args):
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"afl-template-agent-{account}-{args.region}"
    role = session.client("iam").get_role(RoleName=ROLE)["Role"]["Arn"]
    secret = session.client("secretsmanager").describe_secret(
        SecretId="afl-template-agent/openai")["ARN"]
    s3 = session.client("s3")
    s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=account)
    print(f"Target: {account} / {args.region} / {NAME}")
    if input("Deploy this Lambda? [y/N]: ").strip().lower() != "y":
        return
    package = build()
    import hashlib
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    key = f"deployment/lambda/{digest}.zip"
    s3.upload_file(str(package), bucket, key)
    client = session.client("lambda")
    config = dict(Role=role, Runtime="python3.12", Handler="handler.handler",
                  Timeout=300, MemorySize=1024,
                  Environment={"Variables": {"WORKSPACE_BUCKET": bucket,
                    "OPENAI_SECRET_ID": secret, "IMAGE_MODEL": args.model,
                    "IMAGE_SIZE": args.size, "IMAGE_QUALITY": args.quality}})
    code = dict(S3Bucket=bucket, S3Key=key)
    try:
        existing = client.get_function_configuration(FunctionName=NAME)
    except client.exceptions.ResourceNotFoundException:
        existing = None
    if existing:
        if existing["Role"] != role or existing["Architectures"] != ["x86_64"]:
            raise RuntimeError("Existing function has unexpected role or architecture")
        client.update_function_code(FunctionName=NAME, **code)
        client.get_waiter("function_updated_v2").wait(FunctionName=NAME)
        client.update_function_configuration(FunctionName=NAME, **config)
        client.get_waiter("function_updated_v2").wait(FunctionName=NAME)
    else:
        client.create_function(FunctionName=NAME, Code=code,
                               Architectures=["x86_64"], **config)
        client.get_waiter("function_active_v2").wait(FunctionName=NAME)
    current = client.get_function_configuration(FunctionName=NAME)
    print(json.dumps({k: current[k] for k in ("FunctionArn", "State", "Runtime",
                                              "LastUpdateStatus") if k in current}, indent=2))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("lambda")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--model", default="gpt-image-2.6-sunburst")
    p.add_argument("--size", default="1152x2048", choices=["1152x2048"])
    p.add_argument("--quality", default="medium", choices=["low", "medium", "high"])
    p.add_argument("--build-only", action="store_true")
    runtime = sub.add_parser("runtime")
    runtime.add_argument("--region", default="us-east-1")
    runtime.add_argument("--build-only", action="store_true")
    args = parser.parse_args()
    if args.command == "runtime":
        from scripts.runtime_deploy import deploy as deploy_runtime
        deploy_runtime(args)
        return
    if args.build_only:
        build()
    else:
        deploy(args)


if __name__ == "__main__":
    main()

