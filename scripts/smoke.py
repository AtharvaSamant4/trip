"""Historical milestone-1 demo check only. For real deployments use production_smoke.py."""

import http.cookiejar
import io
import json
import os
import urllib.request
import zipfile

from PIL import Image

base = os.environ.get("SMOKE_BASE_URL", "http://localhost:8002")
origin = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",")[0]
client = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)


def request(
    path, method="GET", body=None, content_type="application/json", request_base=None
):
    req = urllib.request.Request(
        (request_base or base) + path,
        data=body,
        method=method,
        headers={"Origin": origin, "Content-Type": content_type},
    )
    with client.open(req, timeout=15) as response:
        return response.status, response.read()


assert (
    request("/health/ready", request_base=os.environ.get("SMOKE_HEALTH_BASE_URL"))[0]
    == 200
)
assert (
    request(
        "/api/v1/access",
        "POST",
        json.dumps({"code": os.environ["TRIP_ACCESS_CODE"]}).encode(),
    )[0]
    == 201
)
image = io.BytesIO()
Image.new("RGB", (32, 32), "green").save(image, format="PNG")
boundary = "trip-memories-smoke-boundary"
body = (
    (
        f'--{boundary}\r\nContent-Disposition: form-data; name="consent"\r\n\r\ntrue\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="references"; filename="test.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    + image.getvalue()
    + f"\r\n--{boundary}--\r\n".encode()
)
status, response = request(
    "/api/v1/searches", "POST", body, f"multipart/form-data; boundary={boundary}"
)
assert status == 201
search_id = json.loads(response)["id"]
result = json.loads(request(f"/api/v1/searches/{search_id}")[1])
assert result["mode"] == "mock" and len(result["items"]) == 3
original = request(result["items"][0]["download_url"])[1]
assert b"<svg" in original
zip_bytes = request(
    f"/api/v1/searches/{search_id}/downloads",
    "POST",
    json.dumps({"media_ids": ["coast", "sunset"]}).encode(),
)[1]
with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
    assert len(archive.namelist()) == 2
    assert archive.read("01-the-coast.svg") == original
assert request("/api/v1/session", "DELETE")[0] == 204
print(
    "PASS: readiness, access cookie, multipart search, protected originals, selected ZIP, deletion"
)
