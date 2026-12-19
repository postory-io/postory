"""Cloudflare R2 storage service using boto3 S3-compatible API."""

import logging
from functools import lru_cache
from typing import BinaryIO

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

from app.config import settings
from app.services.coded_http_error import CodedHTTPException

logger = logging.getLogger(__name__)


# The existing staging sweep expires keys under this prefix after one hour.
STAGING_PREFIX = "chat-incoming/"


def staging_key(user_id, name) -> str:
    return f"{STAGING_PREFIX}{user_id}/{name}"


def _client(endpoint_url: str, *, path_style: bool):
    config = Config(signature_version="s3v4")
    if path_style:
        config = Config(signature_version="s3v4", s3={"addressing_style": "path"})
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=settings.r2_access_key_id,
        aws_secret_access_key=settings.r2_secret_access_key,
        config=config,
        region_name="auto",
    )


@lru_cache
def get_r2_client():
    """Get cached boto3 S3 client configured for Cloudflare R2.

    ``R2_ENDPOINT_URL`` overrides the R2 endpoint for any other S3-compatible
    server (MinIO, Ceph, an on-prem gateway). Those almost never have the
    wildcard DNS that virtual-host addressing needs — botocore's ``auto`` style
    would resolve ``http://postory-media.minio:9000`` and fail — so a custom
    endpoint also forces path-style. R2 itself is untouched by this branch.
    """
    if not settings.r2_configured:
        raise RuntimeError("R2 credentials not configured")

    return _client(
        settings.r2_endpoint_url or f"https://{settings.r2_account_id}.r2.cloudflarestorage.com",
        path_style=bool(settings.r2_endpoint_url),
    )


@lru_cache
def _public_client():
    return _client(settings.r2_public_endpoint_url, path_style=True)


def _signer(*, upload: bool):
    """The client that signs an address others open. A signature holds for one host, so a store with an
    inside address (``http://files:7070``) signs for the one it is reached at from outside.

    A read is signed for it only over https: the networks read nothing else, and a local http address
    is one this server cannot open itself."""
    public = settings.r2_public_endpoint_url
    if public and (upload or public.startswith("https://")):
        return _public_client()
    return get_r2_client()


def _bucket(bucket: str | None) -> str:
    """Resolve the target bucket, defaulting to the main media bucket."""
    return bucket or settings.r2_bucket_name


def generate_presigned_upload_url(
    r2_key: str, content_type: str, expires_in: int = 3600, bucket: str | None = None
) -> str:
    """Generate a presigned PUT URL for direct client upload."""
    client = _signer(upload=True)
    return client.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": _bucket(bucket),
            "Key": r2_key,
            "ContentType": content_type,
        },
        ExpiresIn=expires_in,
    )


def generate_presigned_get_url(
    r2_key: str, expires_in: int = 3600, bucket: str | None = None
) -> str:
    """Generate a presigned GET URL for reading an object."""
    client = _signer(upload=False)
    return client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": _bucket(bucket),
            "Key": r2_key,
        },
        ExpiresIn=expires_in,
    )


def upload_bytes(
    r2_key: str, data: bytes, content_type: str, bucket: str | None = None
) -> None:
    """Upload raw bytes to R2 directly (server-side put_object).

    Used when the backend itself fetches a file (e.g. an image from a link)
    and needs to store it, rather than handing a presigned URL to the client.
    """
    client = get_r2_client()
    client.put_object(
        Bucket=_bucket(bucket),
        Key=r2_key,
        Body=data,
        ContentType=content_type,
    )


#: For :func:`upload_fileobj`. 8 MB parts, at most four in flight, so one
#: upload holds ~32 MB of part buffers however large the file is — the point
#: of streaming a video from disk instead of ``upload_bytes``.
_FILEOBJ_TRANSFER_CONFIG = TransferConfig(
    multipart_threshold=8 * 1024 * 1024,
    multipart_chunksize=8 * 1024 * 1024,
    max_concurrency=4,
)


def upload_fileobj(
    r2_key: str, fileobj: BinaryIO, content_type: str, bucket: str | None = None
) -> None:
    """Stream a readable, seekable file object to R2 (multipart past 8 MB).

    ``upload_bytes`` for a body that must not be held in memory — the MCP
    video attach spools a download to a temp file and streams it from there.
    boto3's transfer manager aborts the multipart upload itself when a part or
    a ``read()`` of ``fileobj`` raises, and re-raises that exception.
    """
    client = get_r2_client()
    client.upload_fileobj(
        fileobj,
        _bucket(bucket),
        r2_key,
        ExtraArgs={"ContentType": content_type},
        Config=_FILEOBJ_TRANSFER_CONFIG,
    )


def read_range(r2_key: str, start: int, length: int, bucket: str | None = None) -> bytes:
    """``length`` bytes of an object from ``start`` (one ranged GET).

    For reading a video's box headers and its moov without the whole file
    (``services/media_video.py``). Raises boto3's error as is.
    """
    client = get_r2_client()
    response = client.get_object(
        Bucket=_bucket(bucket),
        Key=r2_key,
        Range=f"bytes={start}-{start + length - 1}",
    )
    return response["Body"].read()


def download_fileobj(r2_key: str, fileobj: BinaryIO, bucket: str | None = None) -> None:
    """Stream an object into a writable binary file (ranged parts, no full buffer)."""
    client = get_r2_client()
    client.download_fileobj(
        _bucket(bucket), r2_key, fileobj, Config=_FILEOBJ_TRANSFER_CONFIG
    )


def head_object(r2_key: str, bucket: str | None = None) -> dict | None:
    """Check if an object exists in R2. Returns metadata or None.

    boto3 raises ``ClientError`` for every non-2xx response, not just 404 — so a
    rotated credential (403), an R2 outage (5xx) or a throttle (SlowDown) used to
    be indistinguishable from a genuinely missing object, and callers turned all
    of them into "your upload expired" with no signal anywhere. Only the
    not-found codes stay silent; the key itself is never logged (it embeds
    user_id/post_id and this logger ships to product analytics).
    """
    client = get_r2_client()
    try:
        return client.head_object(Bucket=_bucket(bucket), Key=r2_key)
    except client.exceptions.ClientError as e:
        code = (e.response.get("Error") or {}).get("Code")
        if code not in ("404", "NoSuchKey", "NotFound"):
            logger.error(
                "R2 head_object failed (code=%s)",
                code,
                exc_info=True,
                extra={"failure_kind": "r2_head_object_error"},
            )
        return None


def delete_object(r2_key: str, bucket: str | None = None) -> None:
    """Delete a single object from R2."""
    client = get_r2_client()
    try:
        client.delete_object(Bucket=_bucket(bucket), Key=r2_key)
    except Exception:
        logger.error("Failed to delete R2 object: %s", r2_key, exc_info=True)


def delete_objects(r2_keys: list[str], bucket: str | None = None) -> list[str]:
    """Batch delete objects from R2. Returns the keys that were NOT deleted.

    S3's ``DeleteObjects`` answers **200 with a per-key ``Errors[]`` array** on a
    partial failure, so an object can survive the call without raising anything.
    The bucket is publicly readable and the object URLs have typically been
    shared, so a survivor of an account-erasure purge stays fetchable by anyone
    holding the link — the caller has to be able to see that and retry.
    Keys are returned, never logged: they embed user_id/post_id
    and this logger ships to Analytics.
    """
    r2_keys = [key for key in r2_keys if key]
    if not r2_keys:
        return []
    client = get_r2_client()
    target = _bucket(bucket)
    failed: list[str] = []
    # S3 batch delete supports up to 1000 keys per request
    for i in range(0, len(r2_keys), 1000):
        batch = r2_keys[i : i + 1000]
        try:
            resp = client.delete_objects(
                Bucket=target,
                Delete={"Objects": [{"Key": key} for key in batch]},
            )
        except Exception:
            failed.extend(batch)
            logger.error(
                "Failed to batch delete R2 objects",
                exc_info=True,
                extra={"failure_kind": "r2_batch_delete_raised"},
            )
            continue
        errors = (resp or {}).get("Errors") or []
        if errors:
            failed.extend(str(err.get("Key")) for err in errors if err.get("Key"))
            logger.error(
                "R2 batch delete reported %d per-object failures",
                len(errors),
                extra={"failure_kind": "r2_batch_delete_partial"},
            )
    return failed


def list_keys(prefix: str, bucket: str | None = None) -> list[str]:
    """List all object keys under a prefix (handles pagination)."""
    client = get_r2_client()
    target = _bucket(bucket)
    keys: list[str] = []
    token: str | None = None
    while True:
        kwargs = {"Bucket": target, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        resp = client.list_objects_v2(**kwargs)
        keys.extend(obj["Key"] for obj in resp.get("Contents", []))
        if not resp.get("IsTruncated"):
            break
        token = resp.get("NextContinuationToken")
    return keys


class SourceChanged(CodedHTTPException):
    """A browser's upload was written again between its size check and its copy."""

    def __init__(self) -> None:
        super().__init__(409, "The file changed while it was being saved. Upload it again.", code="upload_changed")


def copy_object(source_key: str, dest_key: str, *, at_most: int | None = None) -> None:
    """Server-side copy of an object within the same R2 bucket.

    ``at_most``: the size the source was checked at. A browser can write its upload again for as long as
    its link lives, so a copy that came out bigger than what was counted is deleted and refused
    (:class:`SourceChanged`)."""
    client = get_r2_client()
    try:
        client.copy_object(
            Bucket=settings.r2_bucket_name,
            CopySource={"Bucket": settings.r2_bucket_name, "Key": source_key},
            Key=dest_key,
        )
    except Exception:
        logger.error("Failed to copy R2 object: %s -> %s", source_key, dest_key, exc_info=True)
        raise
    if at_most is not None:
        copied = head_object(dest_key)
        if copied is not None and int(copied.get("ContentLength") or 0) > at_most:
            delete_object(dest_key)
            raise SourceChanged()



MULTIPART_CHUNK_BYTES = 16 * 1024 * 1024
#: A part URL lives as long as the upload's reservation (24 hours from each
#: ``/parts`` read, ``media_library_uploads.upload_parts``): a slow multi-GB
#: upload never outlives its URLs; the client re-reads ``/parts`` on a 403.
MULTIPART_PART_URL_SECONDS = 24 * 3600


def start_multipart(key: str, mime: str) -> str:
    reply = get_r2_client().create_multipart_upload(Bucket=_bucket(None), Key=key, ContentType=mime)
    return reply["UploadId"]


def multipart_parts(key: str, upload_id: str) -> dict[int, dict]:
    client = get_r2_client()
    pages = client.get_paginator("list_parts").paginate(Bucket=_bucket(None), Key=key, UploadId=upload_id)
    return {part["PartNumber"]: part for page in pages for part in page.get("Parts", [])}


def presign_part(key: str, upload_id: str, number: int, size: int) -> str:
    return _signer(upload=True).generate_presigned_url(
        "upload_part",
        Params={"Bucket": _bucket(None), "Key": key, "UploadId": upload_id,
                "PartNumber": number, "ContentLength": size},
        ExpiresIn=MULTIPART_PART_URL_SECONDS,
    )


def finish_multipart(key: str, upload_id: str, parts: list[dict]) -> None:
    get_r2_client().complete_multipart_upload(
        Bucket=_bucket(None), Key=key, UploadId=upload_id,
        MultipartUpload={"Parts": [{"PartNumber": p["PartNumber"], "ETag": p["ETag"]} for p in parts]},
    )


def list_multipart_uploads(prefix: str, *, bucket: str | None = None) -> list[tuple[str, str]]:
    """Collect all unfinished uploads under the owner prefix before mutating any page."""
    # MinIO's Prefix filter matches the complete object name for unfinished
    # uploads. On a custom endpoint, page its inventory and filter locally.
    from urllib.parse import urlsplit

    params = {"Bucket": _bucket(bucket)}
    hostname = urlsplit(settings.r2_endpoint_url or "").hostname
    if not hostname or hostname.endswith(".r2.cloudflarestorage.com"):
        params["Prefix"] = prefix
    pages = get_r2_client().get_paginator("list_multipart_uploads").paginate(**params)
    return [
        (upload["Key"], upload["UploadId"])
        for page in pages for upload in page.get("Uploads", [])
        if upload["Key"].startswith(prefix)
    ]


def abort_multipart(key: str, upload_id: str, *, bucket: str | None = None) -> None:
    from botocore.exceptions import ClientError

    try:
        get_r2_client().abort_multipart_upload(Bucket=_bucket(bucket), Key=key, UploadId=upload_id)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchUpload":
            raise


def object_sha256(key: str) -> str:
    import hashlib

    response = get_r2_client().get_object(Bucket=_bucket(None), Key=key)
    digest = hashlib.sha256()
    with response["Body"] as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()
