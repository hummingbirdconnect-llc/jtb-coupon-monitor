"""One encrypted diagnostic for Coupon Monitor 715. No network or retries."""
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zlib

JST = timezone(timedelta(hours=9))
TARGET = {"2609young": [3000], "2611mdscp": [5000, 3000, 1000],
          "2601green": [8000, 12000, 16000, 20000]}
ROOT = "https://www.jtb.co.jp/myjtb/campaign/coupon/"
EXPECTED = {
    "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY_ID": "1151789613",
    "GITHUB_REPOSITORY": "hummingbirdconnect-llc/jtb-coupon-monitor",
    "GITHUB_ACTOR": "hummingbirdconnect-llc", "GITHUB_JOB": "monitor",
    "GITHUB_WORKFLOW_REF": "hummingbirdconnect-llc/jtb-coupon-monitor/.github/workflows/coupon-monitor.yml@refs/heads/main",
    "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
    "GITHUB_RUN_NUMBER": "715", "GITHUB_RUN_ATTEMPT": "1",
}
DAY = "2026-12-17"
CERT = b"""-----BEGIN CERTIFICATE-----
MIIEDzCCAnegAwIBAgIUb9eLs8IkssEWlWPjrZfSNJwEWt4wDQYJKoZIhvcNAQEL
BQAwFzEVMBMGA1UEAwwMSlRCLTIwMjYxMjE3MB4XDTI2MTIxNjEwMzEwNFoXDTI2
MTIyMzEwMzEwNFowFzEVMBMGA1UEAwwMSlRCLTIwMjYxMjE3MIIBojANBgkqhkiG
9w0BAQEFAAOCAY8AMIIBigKCAYEAypYIpyAdtK7SuIEIT+CR+Lr9J9CNMFVA3Pey
vns4jlc+OXpeE2HDSzFaW5M7HRf8Bc51+XfS4y6C5i+nLLA3XSMi7CmRt47U7R9V
imkIY+lae8c27gePCiXvWa7+VFtwPe1ZtK5oxdoJj0jO0zSMoTB6BOZBYHlWrEiv
rRElHTzv/GVeIovAxH99Q7LEIz8j9v8UXraZp67dRgMnXeuCoAbJSv34jUb5A2pD
XBXCV5CWtFTXuMFBp2LNnbIhFpScZr4fTgJDNXQuftWvWFLTwi+6iEK28B1L86C1
+4PrbkpqMFcJKN8b3OjrvRjy3euZ04XN+ApNXXuo2Wajgo/Xd7WdoiCuBz3nbl1f
pRhpaMpvfHOvVTyy9+rEXcvfB+sFO/P2G0y6mEbC/LJQJtlU0Ter6MAJAhmcIC5k
z2usMkIGuHrf/Q9sA7e1KwXK641Tp1NYQKrUi8pyXTKwLSH5/gon+EMxqoTJJlWH
xjp0WonmKav71Kojwr4x91lsCWNZAgMBAAGjUzBRMB0GA1UdDgQWBBSWKbvdZNNb
hNewQ8/8+ihEHVOPfTAfBgNVHSMEGDAWgBSWKbvdZNNbhNewQ8/8+ihEHVOPfTAP
BgNVHRMBAf8EBTADAQH/MA0GCSqGSIb3DQEBCwUAA4IBgQCHlwWWzTEZ3aP5tZFj
3Ix/txhAaf6E6UBeBKMFWO8x9DE1IfL9SXWWlUozuMNWfemXOJWqJ3A7vyM7LLbl
4MT4YxTHahj39VSJ0T3bygoZZycY9IsKnFbPlpNHz/LXQv/IQ1WJY0rbq2/4azsP
OdC+hGM9I4obciReSV9YU19FH1rWeTGqYUAs/3o1jKbHS48Tr/duvWfjp5E5t1f/
adivyMEO7fozMbl/6zaL+4fh353Gjyo/3Vk9vsza6hvsC+KiJrDokP561L+ZJptP
5/pLk1cvWC6FhR3+rEJrHi8AsRnivqZfYp1LDWzcR8cbThP7pmedgn0291CVyNw7
R+NjT7omgQz6mZp6C/G9qgTbhnNqtQMQfCr0MY2E6ZN/TYoQC6LatVeeM2KI3Ppc
reBNsQIjT3ePYcInirUQXfzpX+REoH7sZQ9nCfp+pJZz+nha7BIyfgEsPK1uGW6o
kw+/V53ZLYbUk1vX0V1OxdxymAzVzcw8s0rd9Th0ZpG2XWg=
-----END CERTIFICATE-----
"""


def stamp():
    now = datetime.now(JST)
    if now.date().isoformat() != DAY or not (now.hour == 6 and 8 <= now.minute < 35):
        raise ValueError
    return now.isoformat(timespec="seconds")


def seal(payload, folder):
    cert = folder / "recipient.pem"
    cert.write_bytes(CERT)
    result = subprocess.run(
        ["openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "DER", str(cert)],
        input=zlib.compress(json.dumps(payload, sort_keys=True).encode()),
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True)
    if not result.stdout:
        raise ValueError
    return base64.b64encode(result.stdout)


def start():
    env = os.environ
    if any(env.get(k) != v for k, v in EXPECTED.items()):
        return None
    stamp()
    run = env["GITHUB_RUN_ID"]
    inputs = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())["inputs"]
    if (not run.isdecimal() or inputs.get("provider_id") != "all"
            or inputs.get("run_scope") != "due" or str(inputs.get("deep_dive")).lower() != "true"):
        return None
    if subprocess.check_output(["git", "rev-parse", "HEAD"], timeout=2).decode().strip() != env["GITHUB_SHA"]:
        return None
    summary = Path(env["GITHUB_STEP_SUMMARY"])
    # Atomic claim, including on a second invocation within the same job.
    folder = Path(env["RUNNER_TEMP"]) / "jtb-observation-715"
    folder.mkdir(mode=0o700)
    return Trial(run, folder, summary)


class Trial:
    def __init__(self, run, folder, summary):
        self.run, self.folder, self.summary = run, folder, summary
        self.details, self.tiers = {}, {k: [] for k in TARGET}

    def listing(self, coupons):
        selected = [c for c in coupons if c["id"] in TARGET]
        if len(selected) != 3 or {c["id"] for c in selected} != TARGET.keys():
            raise ValueError
        for c in selected:
            if c["category"] != "国内" or c["detail_url"] != ROOT + "detail/" + c["id"] + "/page.asp":
                raise ValueError

    def detail(self, url, response, detail):
        for key, amounts in TARGET.items():
            if url != ROOT + "detail/" + key + "/page.asp":
                continue
            passwords = detail["passwords"]
            if (key in self.details or response.status_code != 200 or response.url != url
                    or len(set(passwords)) != len(amounts) or len(passwords) != len(amounts)
                    or not all(passwords)):
                raise ValueError
            self.details[key] = [stamp(), sha256(response.content).hexdigest()]

    def stock(self, coupon, password, response, data):
        key = coupon["id"]
        if key not in TARGET:
            return
        i = len(self.tiers[key])
        if (key not in self.details or coupon["category"] != "国内"
                or coupon["detail_url"] != ROOT + "detail/" + key + "/page.asp"
                or coupon["detail_data"]["passwords"][i] != password
                or response.status_code != 200 or response.url.split("?")[0] != ROOT + "api/password-stock"
                or data["Result"] != "0"):
            raise ValueError
        info, = data["PasswordInfo"]
        if (info["Password"] != password or info["DiscountAmount"] != TARGET[key][i]
                or type(info["StockCount"]) is not int or info["StockCount"] < 0
                or info["SoldOutFlag"] not in (0, 1)):
            raise ValueError
        self.tiers[key].append([stamp(), sha256(response.content).hexdigest(),
                                info["DiscountAmount"], info["StockCount"], bool(info["SoldOutFlag"])])

    def finish(self, daily):
        # Compare to the existing output without copying passwords or response bodies.
        selected = [c for c in json.loads(daily.read_text()) if c["id"] in TARGET]
        if len(selected) != 3 or {c["id"] for c in selected} != TARGET.keys():
            raise ValueError
        for c in selected:
            key = c["id"]
            rows = self.tiers[key]
            if (c["stock_source"] != "password_stock_api" or len(rows) != len(TARGET[key])
                    or [t["password"] for t in c["stock_tiers"]] != c["detail_data"]["passwords"]
                    or [r[2:] for r in rows] != [[t["discount_amount"], t["stock_count"], t["sold_out"]]
                                               for t in c["stock_tiers"]]):
                raise ValueError
        blob = seal(dict(run=self.run, details=self.details, tiers=self.tiers), self.folder)
        stamp()
        with self.summary.open("ab") as out:
            out.write(b"\nJTB-715 (encrypted)\n\n```\n" + blob + b"\n```\n")
