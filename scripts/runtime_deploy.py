"""Build and upload an ARM64 Linux Runtime ZIP, for console deployment."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
import boto3

ROOT = Path(__file__).resolve().parents[1]

def build():
    stage = ROOT / "build" / "runtime"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    subprocess.run([sys.executable, "-m", "pip", "install",
                    "--platform", "manylinux2014_aarch64",
                    "--implementation", "cp", "--python-version", "3.12",
                    "--abi", "cp312", "--only-binary=:all:", "--target", str(stage),
                    "-r", str(ROOT / "agent/requirements.txt")], check=True)
    for folder, names in {"agent": ("__init__.py", "runtime.py", "strands_agent.py", "preparation.py", "batch.py", "validator.py", "events.py"),
                          "tools": ("__init__.py", "gateway_client.py", "scenario_config.py", "s3_storage.py", "master_assets.py")}.items():
        (stage / folder).mkdir(exist_ok=True)
        for name in names:
            shutil.copy2(ROOT / folder / name, stage / folder / name)
    # Root entry point keeps package imports available.
    (stage / "main.py").write_text("from agent.runtime import app\napp.run()\n", encoding="utf-8")
    dest = ROOT / "dist" / "runtime.zip"
    dest.parent.mkdir(exist_ok=True)
    total = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in stage.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                data = p.read_bytes()
                total += len(data)
                info = zipfile.ZipInfo(p.relative_to(stage).as_posix())
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    if dest.stat().st_size > 250_000_000 or total > 750_000_000:
        raise RuntimeError("Runtime archive exceeds deployment size limit")
    print(f"Built {dest} ({dest.stat().st_size:,} bytes)")
    return dest

def deploy(args):
    package = build()
    if args.build_only:
        return
    session = boto3.Session(region_name=args.region)
    account = session.client("sts").get_caller_identity()["Account"]
    bucket = f"afl-template-agent-{account}-{args.region}"
    s3 = session.client("s3")
    s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=account)
    key = "deployment/runtime/" + hashlib.sha256(package.read_bytes()).hexdigest() + ".zip"
    print(f"Upload to s3://{bucket}/{key}")
    if input("Upload Runtime package? [y/N]: ").strip().lower() != "y":
        return
    s3.upload_file(str(package), bucket, key, ExtraArgs={"ExpectedBucketOwner": account})
    print(f"S3 URI: s3://{bucket}/{key}")
    print("Package uploaded. Create the Runtime in the AWS Console; no Runtime created by this script.")

