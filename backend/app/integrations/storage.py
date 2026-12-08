"""Object storage interface: local filesystem (dev/test) and S3-compatible (MinIO/S3). Objects are private;
downloads use short-lived signed URLs."""

from __future__ import annotations

import base64
import time
from abc import ABC, abstractmethod
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.security import constant_time_equals, hmac_sha256


class Storage(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def signed_url(self, key: str, filename: str, expires_seconds: int) -> str: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    def ensure_ready(self) -> None:
        """Create whatever the backend needs before first use (idempotent). Nothing by default."""
        return None


class LocalStorage(Storage):
    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise NotFound()
        return p

    def put(self, key: str, data: bytes, content_type: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key: str) -> bytes:
        p = self._path(key)
        if not p.exists():
            raise NotFound()
        return p.read_bytes()

    def delete(self, key: str) -> None:
        p = self._path(key)
        if p.exists():
            p.unlink()

    def signed_url(self, key: str, filename: str, expires_seconds: int) -> str:
        settings = get_settings()
        exp = int(time.time()) + expires_seconds
        payload = f"{key}|{exp}"
        sig = hmac_sha256(settings.secret_key, payload)
        token = base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode().rstrip("=")
        return f"{settings.api_prefix}/files/{token}"

    @staticmethod
    def verify_token(token: str) -> str:
        settings = get_settings()
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
            key, exp, sig = raw.rsplit("|", 2)
        except Exception as e:
            raise NotFound() from e
        if not constant_time_equals(sig, hmac_sha256(settings.secret_key, f"{key}|{exp}")) or int(exp) < time.time():
            raise NotFound()
        return key


class S3Storage(Storage):
    def __init__(self):
        import boto3

        s = get_settings()
        self.bucket = s.s3_bucket
        creds = dict(aws_access_key_id=s.s3_access_key, aws_secret_access_key=s.s3_secret_key, region_name=s.s3_region)
        self.client = boto3.client("s3", endpoint_url=s.s3_endpoint_url, **creds)
        # Signed URLs embed the host, so sign with the browser-reachable endpoint when one is configured.
        self.signer = (boto3.client("s3", endpoint_url=s.s3_public_endpoint_url, **creds)
                       if s.s3_public_endpoint_url else self.client)

    def ensure_ready(self) -> None:
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
                raise
            # New buckets are private by default; objects are only reachable through signed URLs.
            region = get_settings().s3_region
            extra = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
            self.client.create_bucket(Bucket=self.bucket, **extra)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        sse = get_settings().s3_server_side_encryption
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type,
                               **({"ServerSideEncryption": sse} if sse else {}))

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def signed_url(self, key: str, filename: str, expires_seconds: int) -> str:
        return self.signer.generate_presigned_url(
            "get_object", ExpiresIn=expires_seconds,
            Params={"Bucket": self.bucket, "Key": key, "ResponseContentDisposition": f'attachment; filename="{filename}"'})


class AttachmentScanner:
    """Malware-scan hook. The default implementation does not scan and marks files `skipped`; plug a real scanner
    (e.g. ClamAV) by subclassing and setting it in `get_scanner`."""

    def scan(self, data: bytes, filename: str) -> str:
        return "skipped"


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        s = get_settings()
        _storage = S3Storage() if s.storage_backend == "s3" else LocalStorage(s.storage_local_path)
    return _storage


def get_scanner() -> AttachmentScanner:
    return AttachmentScanner()


if __name__ == "__main__":  # `python -m app.integrations.storage` prepares storage (used on container start)
    get_storage().ensure_ready()
    print(f"storage ready: {get_settings().storage_backend}")
