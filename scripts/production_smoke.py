"""Opt-in real deployment check. Uses an enrolled, explicitly consented selfie; no fixtures."""

import argparse
import getpass
import http.cookiejar
import json
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", required=True, help="Frontend origin or direct API origin"
    )
    parser.add_argument(
        "--origin", required=True, help="Configured frontend HTTPS origin"
    )
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--consented", action="store_true", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    if not (
        base.startswith("https://")
        or base.startswith("http://localhost:")
        or base.startswith("http://127.0.0.1:")
    ):
        parser.error("Use HTTPS, except for local development.")
    data = args.reference.read_bytes()
    if len(data) > 4 * 1024 * 1024:
        parser.error("Use a reference smaller than 4 MiB.")
    code = getpass.getpass("Shared trip access code: ")

    def client():
        return urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    first, second = client(), client()

    def request(agent, path, method="GET", body=None, headers=None):
        return agent.open(
            urllib.request.Request(
                base + path,
                data=body,
                method=method,
                headers={"Origin": args.origin, **(headers or {})},
            ),
            timeout=90,
        )

    def json_request(agent, path, method="GET", body=None):
        with request(
            agent,
            path,
            method,
            json.dumps(body).encode() if body is not None else None,
            {"Content-Type": "application/json"},
        ) as response:
            return json.load(response)

    def wait(path):
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            result = json_request(first, path)
            if result["status"] == "ready":
                return result
            if result["status"] in {"failed", "expired"}:
                raise RuntimeError(
                    "Processing failed; inspect administrator job status."
                )
            time.sleep(2)
        raise TimeoutError(
            "Processing did not complete before the configured deadline."
        )

    try:
        for agent in (first, second):
            result = json_request(agent, "/api/v1/access", "POST", {"code": code})
            assert result["mode"] == "real"
        boundary = uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="consent"\r\n\r\ntrue\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="references"; filename="reference.jpg"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode() + data
        body += f"\r\n--{boundary}--\r\n".encode()
        with request(
            first,
            "/api/v1/searches",
            "POST",
            body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
        ) as response:
            search = json.load(response)
        path = f"/api/v1/searches/{search['id']}"
        result = wait(path)
        assert result["items"], (
            "No matches: use a consented, enrolled participant present in the indexed album."
        )
        try:
            request(second, path).close()
        except urllib.error.HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError("Cross-session search isolation failed.")
        item = result["items"][0]
        with request(
            first, item["download_url"], headers={"Range": "bytes=0-1023"}
        ) as response:
            assert response.status == 206 and response.read(1025)
        for video in (i for i in result["items"] if i["kind"] == "video"):
            with request(
                first, video["download_url"], headers={"Range": "bytes=0-1023"}
            ) as response:
                assert response.status == 206 and response.headers.get("Content-Range")
            break
        export = json_request(
            first, path + "/downloads", "POST", {"media_ids": [item["id"]]}
        )
        ready = wait(path + f"/downloads/{export['id']}")
        with tempfile.TemporaryFile() as output:
            with request(first, ready["download_url"]) as response:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            output.seek(0)
            with zipfile.ZipFile(output) as archive:
                assert len(archive.infolist()) == 1 and archive.testzip() is None
        print(
            "PASS: real search, protected byte ranges, ZIP integrity, session isolation."
        )
    finally:
        for agent in (first, second):
            try:
                request(agent, "/api/v1/session", "DELETE").close()
            except (urllib.error.URLError, TimeoutError):
                print(
                    "Session cleanup unavailable; automatic expiry remains in effect."
                )


if __name__ == "__main__":
    main()
