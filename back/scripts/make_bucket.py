"""Makes the bundled store's bucket: a file opens by its address, and no one can list them."""
import json

from botocore.exceptions import ClientError

from app.config import settings
from app.services.r2_storage import get_r2_client

store, bucket = get_r2_client(), settings.r2_bucket_name
try:
    store.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "auto"})
except ClientError as refused:
    if refused.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
        raise
store.put_bucket_policy(Bucket=bucket, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{
    "Effect": "Allow", "Principal": {"AWS": ["*"]}, "Action": ["s3:GetObject"], "Resource": [f"arn:aws:s3:::{bucket}/*"]}]}))
