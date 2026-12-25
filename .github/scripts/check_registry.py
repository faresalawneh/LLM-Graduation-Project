"""Check the private destination without placing credentials in command arguments."""
import http.client
import json
import os
import re


def request(method, path, payload=None, token=None):
    connection = http.client.HTTPSConnection("hub.docker.com", timeout=30)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        connection.request(method, path, body=json.dumps(payload) if payload else None,
                           headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Docker Hub {path} returned HTTP {response.status}")
        return json.load(response)
    finally:
        connection.close()


def verify(namespace, secret):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", namespace) or not secret:
        raise ValueError("Invalid Docker Hub credentials or namespace")
    auth = request("POST", "/v2/auth/token", {"identifier": namespace, "secret": secret})
    token = auth["access_token"]
    if not isinstance(token, str) or not token:
        raise ValueError("Missing Docker Hub access token")
    name = "llm-observability-grafana-private"
    repo = request("GET", f"/v2/namespaces/{namespace}/repositories/{name}", token=token)
    if (repo.get("namespace") != namespace or repo.get("name") != name
            or repo.get("is_private") is not True):
        raise ValueError(f"Cannot confirm private repository {namespace}/{name}")


if __name__ == "__main__":
    verify(os.environ["DOCKERHUB_USERNAME"], os.environ["DOCKERHUB_TOKEN"])
