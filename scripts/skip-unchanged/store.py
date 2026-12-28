import os
import subprocess

from inputs import NotReusable

NOT_FOUND = 22


def request(name, *options):
    endpoint, bucket = os.environ["PASS_STORE_ENDPOINT"], os.environ["PASS_STORE_BUCKET"]
    config = [
        f'url = "http://{endpoint}/{bucket}/passes/{name}"',
        f'user = "{os.environ["PASS_STORE_KEY"]}:{os.environ["PASS_STORE_SECRET"]}"',
        f'aws-sigv4 = "aws:amz:{os.environ["PASS_STORE_REGION"]}:s3"',
        "silent",
        "show-error",
        "fail",
        "max-time = 10",
        "max-filesize = 16384",
        *options,
    ]
    return subprocess.run(["curl", "--config", "-"], input="\n".join(config), capture_output=True, text=True, timeout=20)


def read(name):
    result = request(name)
    if result.returncode == NOT_FOUND:
        raise NotReusable("no recorded run")
    if result.returncode:
        raise NotReusable(f"store unavailable: {result.stderr.strip()}")
    return result.stdout.strip()


def write(name, token):
    result = request(name, "request = PUT", f'data-binary = "{token}"')
    if result.returncode:
        raise OSError(result.stderr.strip())
