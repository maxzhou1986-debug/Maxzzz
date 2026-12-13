"""Read-only HiThink A-share snapshots. No third-party dependencies."""
import argparse
import getpass
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError

DEFAULT = "300308.SZ,300502.SZ,300394.SZ"
SECRET = Path.home() / ".config" / "hithink-radar" / "key"
ENV = "HITHINK_FINANCE_API_KEY"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def snapshot(codes=DEFAULT, key=None):
    symbols = list(dict.fromkeys(codes.upper().split(",")))
    if not 1 <= len(symbols) <= 30 or not all(
        re.fullmatch(r"[0-9]{6}\.(SZ|SH|BJ)", s) for s in symbols
    ):
        raise ValueError("Expected 1 to 30 A-share symbols")
    key = key or os.getenv(ENV)
    if not key and not os.getenv("CI") and SECRET.is_file():
        if SECRET.stat().st_mode & 0o077:
            raise RuntimeError("Key file must be private")
        key = SECRET.read_text().strip()
    if not key:
        raise RuntimeError("Missing " + ENV)
    url = "https://fuyao.aicubes.cn/api/a-share/prices/snapshot?thscodes="
    req = Request(url + ",".join(symbols), headers={"X-api-key": key})
    try:
        with build_opener(NoRedirect).open(req, timeout=35) as resp:
            if resp.status != 200:
                raise RuntimeError("HTTP failure")
            body = json.load(resp)
    except HTTPError as exc:
        raise RuntimeError("HTTP " + str(exc.code)) from None
    except Exception:
        raise RuntimeError("Network or response decoding error") from None
    if body.get("code") != 0:
        code = body.get("code")
        raise RuntimeError("HiThink error " + (str(code) if type(code) is int else "unknown"))
    data = body["data"]
    rows = data["item"]
    if {r["thscode"] for r in rows} != set(symbols) or len(rows) != len(symbols):
        raise RuntimeError("Incomplete snapshot")
    if not isinstance(data["timestamp"], int) or not all(
        math.isfinite(r[k]) and r[k] >= 0
        for r in rows for k in ("last_price", "turnover", "volume")
    ):
        raise RuntimeError("Invalid snapshot")
    return data


def configure():
    if os.name != "posix" or os.getenv("CI"):
        raise RuntimeError("Use " + ENV + " on this platform")
    key = getpass.getpass("HiThink API key: ").strip()
    if not key:
        raise RuntimeError("Empty key")
    result = snapshot(key=key)
    SECRET.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=SECRET.parent, mode="w", delete=False) as f:
        f.write(key)
    os.replace(f.name, SECRET)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", default=DEFAULT)
    parser.add_argument("--configure", action="store_true", help="Validate and save locally (POSIX, mode 0600)")
    parser.add_argument("--check", action="store_true", help="Only print the verified row count")
    args = parser.parse_args()
    try:
        result = configure() if args.configure else snapshot(args.codes)
        if args.check or args.configure or os.getenv("CI"):
            print("HiThink snapshot verified, rows:", len(result["item"]))
        else:
            print(json.dumps(result, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, OSError):
        raise SystemExit("Invalid input, local configuration or response")
    except RuntimeError as error:
        raise SystemExit(str(error))
