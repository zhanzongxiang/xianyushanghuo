"""Container process/configuration probe; does not require a plaintext password.

An authenticated HTTPS/database acceptance check is still required on deployment.
"""
from http.client import HTTPConnection
import os
from pathlib import Path
import sys

from xianyu_pipeline.cloud_grants import GrantStore, load_settings


def main():
    path = Path("/etc/xianyu-cloud/gateway.json")
    connection = None
    try:
        settings = load_settings(path)
        GrantStore(path).authorization()
        host = os.environ.get("XIANYU_BIND_HOST", "127.0.0.1")
        connection = HTTPConnection(host, 8781, timeout=3)
        connection.request("GET", "/v1/health", headers={"Host": settings["allowed_hosts"][0]})
        response = connection.getresponse()
        # Missing credentials must remain rejected; do not generate usage statistics.
        if response.status != 401:
            raise ValueError("Unexpected gateway response")
        response.read()
    except Exception:
        print("Gateway process/configuration probe failed", file=sys.stderr)
        return 1
    finally:
        if connection is not None:
            connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
