#!/usr/bin/env python3
"""Run worker-comfyui's stock handler with a corrected S3 client.

worker-comfyui 5.5.1 (runpod~=1.7.12) uploads results through
runpod.serverless.utils.rp_upload, which has two defects for Cloudflare R2:

  1. get_boto_client() never sets an S3 addressing style, so boto3 uses
     virtual-hosted-style requests (``<bucket>.<account>.r2.cloudflarestorage.com``)
     which R2 does not serve. Every PutObject fails, typically as AccessDenied.

  2. upload_image() without an explicit bucket name falls back to
     ``time.strftime("%m-%y")`` -- i.e. a bucket named after the current
     month. worker-comfyui calls it without a bucket name, so the upload
     targets a bucket that does not exist.

Both are fixed here by replacing those two functions before the stock handler
runs. Nothing else is reimplemented: ComfyUI execution, input validation,
output collection and the response shape all remain stock, so the payload
still looks like::

    {"images": [{"filename": "...", "type": "s3_url", "data": "<url>"}]}

Configuration is entirely by environment variable, set on the Runpod endpoint:

    BUCKET_ENDPOINT_URL      e.g. https://<account>.r2.cloudflarestorage.com
                             (must NOT include the bucket name -- path-style
                             addressing puts it in the request path)
    BUCKET_ACCESS_KEY_ID
    BUCKET_SECRET_ACCESS_KEY
    BUCKET_NAME              the bucket to write to
    BUCKET_REGION            defaults to "auto", which R2 requires

If BUCKET_ENDPOINT_URL is unset the stock handler skips uploading entirely and
returns base64 as before, so this image still works without storage.
"""

import importlib.util
import os
import sys
import time
import uuid

import boto3
from botocore.client import Config
from boto3.s3.transfer import TransferConfig

from runpod.serverless.utils import rp_upload

STOCK_HANDLER_PATH = "/stock_handler.py"
PRESIGN_EXPIRES_SECONDS = 604800  # 7 days, same as rp_upload


def _endpoint_url():
    return os.environ.get("BUCKET_ENDPOINT_URL", None)


def _bucket_name():
    """Explicit bucket. Never fall back to rp_upload's month-year default."""
    return os.environ.get("BUCKET_NAME", None)


def get_boto_client(bucket_creds=None):
    """Drop-in replacement for rp_upload.get_boto_client.

    Accepts the same optional ``bucket_creds`` dict, but always builds the
    client with path-style addressing and an explicit region.
    """
    if bucket_creds:
        endpoint_url = bucket_creds.get("endpointUrl")
        access_key_id = bucket_creds.get("accessId")
        secret_access_key = bucket_creds.get("accessSecret")
    else:
        endpoint_url = _endpoint_url()
        access_key_id = os.environ.get("BUCKET_ACCESS_KEY_ID", None)
        secret_access_key = os.environ.get("BUCKET_SECRET_ACCESS_KEY", None)

    if not (endpoint_url and access_key_id and secret_access_key):
        return None, None

    # R2 requires region "auto"; path-style is required because R2 does not
    # serve virtual-hosted-style bucket subdomains.
    region = os.environ.get("BUCKET_REGION", "auto")

    boto_config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        retries={"max_attempts": 3, "mode": "standard"},
    )
    transfer_config = TransferConfig(
        multipart_threshold=1024 * 25,
        max_concurrency=os.cpu_count() or 1,
        multipart_chunksize=1024 * 25,
        use_threads=True,
    )

    session = boto3.session.Session()
    boto_client = session.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=boto_config,
        region_name=region,
    )
    return boto_client, transfer_config


def upload_image(job_id, image_location, result_index=0, results_list=None,
                 bucket_name=None):
    """Drop-in replacement for rp_upload.upload_image.

    Same signature and same return value (a presigned GET URL), but writes to
    BUCKET_NAME instead of a month-named bucket.
    """
    image_name = str(uuid.uuid4())[:8]
    bucket = bucket_name or _bucket_name()

    boto_client, _ = get_boto_client()

    file_extension = os.path.splitext(image_location)[1]
    content_type = "image/" + file_extension.lstrip(".")

    with open(image_location, "rb") as input_file:
        output = input_file.read()

    if boto_client is None or not bucket:
        # No storage configured: mirror rp_upload's local fallback so the
        # handler still returns something usable.
        print("worker-comfyui - No bucket configured, saving to simulated_uploaded")
        os.makedirs("simulated_uploaded", exist_ok=True)
        sim_location = f"simulated_uploaded/{image_name}{file_extension}"
        with open(sim_location, "wb") as file_output:
            file_output.write(output)
        if results_list is not None:
            results_list[result_index] = sim_location
        return sim_location

    key = f"{job_id}/{image_name}{file_extension}"
    boto_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=output,
        ContentType=content_type,
    )

    presigned_url = boto_client.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=PRESIGN_EXPIRES_SECONDS,
    )

    if results_list is not None:
        results_list[result_index] = presigned_url

    return presigned_url


# Patch before the stock handler is executed, so its module-level import of
# rp_upload and any later `rp_upload.upload_image(...)` call resolve to ours.
rp_upload.get_boto_client = get_boto_client
rp_upload.upload_image = upload_image


def _load_stock_handler():
    """Execute /stock_handler.py without letting it start its own server.

    The stock file ends with ``if __name__ == "__main__": runpod.serverless.start(...)``,
    and exec_module() gives it the name "stock_handler", so it will not
    self-start. We start it below instead.
    """
    if not os.path.exists(STOCK_HANDLER_PATH):
        raise SystemExit(
            f"{STOCK_HANDLER_PATH} is missing. The Dockerfile must run "
            f"`cp /handler.py /stock_handler.py` before copying this file over "
            f"/handler.py."
        )

    spec = importlib.util.spec_from_file_location("stock_handler", STOCK_HANDLER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["stock_handler"] = module
    spec.loader.exec_module(module)
    return module


def main():
    import runpod

    stock = _load_stock_handler()

    bucket = _bucket_name()
    if _endpoint_url():
        print(
            "worker-comfyui - S3 upload enabled "
            f"(bucket={bucket!r}, region={os.environ.get('BUCKET_REGION', 'auto')!r}, "
            "path-style addressing)"
        )
        if not bucket:
            print(
                "worker-comfyui - WARNING: BUCKET_ENDPOINT_URL is set but "
                "BUCKET_NAME is empty; uploads will fall back to local storage."
            )
    else:
        print("worker-comfyui - No BUCKET_ENDPOINT_URL set, returning base64")

    print(f"worker-comfyui - Starting handler (patched S3) at {time.strftime('%H:%M:%S')}")
    runpod.serverless.start({"handler": stock.handler})


if __name__ == "__main__":
    main()
