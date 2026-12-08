"""Load and cache settings values stored in AWS Secrets Manager."""

import json

import boto3
from botocore.exceptions import ClientError


_secrets_cache = {}


def get_secret(secret_name, region_name="us-west-2", version_id=None):
    """Retrieve a secret from AWS Secrets Manager with caching."""
    key = (region_name, secret_name, version_id)
    if key in _secrets_cache:
        return _secrets_cache[key]

    client = boto3.client(service_name="secretsmanager", region_name=region_name)
    params = {"SecretId": secret_name}
    if version_id is not None:
        params["VersionId"] = version_id
    try:
        response = client.get_secret_value(**params)
        if "SecretBinary" in response:
            secret = response["SecretBinary"]
        else:
            secret = response["SecretString"]
            try:
                secret = json.loads(secret)
            except json.JSONDecodeError:
                pass
        _secrets_cache[key] = secret
        return secret
    except ClientError as e:
        raise Exception(f"Failed to retrieve secret {secret_name}: {e}")
