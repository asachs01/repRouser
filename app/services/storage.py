"""Object storage helpers (DigitalOcean Spaces / S3-compatible)."""
import boto3

from app.config import get_settings


def audio_key(draft_id: str) -> str:
    """Pure: return the object key for a draft's audio file."""
    return f"audio/{draft_id}.webm"


def upload_audio(draft_id: str, data: bytes) -> str:
    """Upload audio bytes and return the public URL."""
    settings = get_settings()
    endpoint = settings.spaces_endpoint.rstrip("/")
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=settings.spaces_key,
        aws_secret_access_key=settings.spaces_secret,
        region_name=settings.spaces_region,
    )
    key = audio_key(draft_id)
    client.put_object(
        Bucket=settings.spaces_bucket,
        Key=key,
        Body=data,
        ACL="public-read",
        ContentType="audio/webm",
    )
    return f"{endpoint}/{settings.spaces_bucket}/{key}"
