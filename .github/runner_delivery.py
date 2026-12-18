"""이 포크의 승인된 B 실행에서만 일회용 수신자를 만들고 검증된 ZIP을 넘긴다."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from urllib import error, parse, request

REPO = "jha0313/review-plugin-more-itertools"
BASE = "review-ab/base"
REF = "review-ab/delivery-88a162bc27d14902"
SHA = "d9d92d23a5e014ab32ce5fda5873c6f2750e23f91608fa70d0d66b1fbfa28266"
HEADS = {
    8: ("review-ab/b-1", "f724910e319de505edbcd27983a80afac33e3737"),
    10: ("review-ab/b-2", "4457f76de15488a6d0aa84ffaff2ab55ddc0badf"),
    13: ("review-ab/b-3", "caccd8d0bf9d2beb5077de0a9555ca3ef0ac9fb7"),
}
LIMIT = 512 * 1024
OPENSSL = "openssl"


def check(ok):
    if not ok:
        raise ValueError("실행 정보 또는 전달 파일을 확인하지 못했어요")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def validate_pr(pr):
    number = pr["number"]
    check(type(number) is int and number in HEADS)
    check(pr["state"] == "open" and pr["draft"] is False)
    check(pr["base"]["repo"]["full_name"] == pr["head"]["repo"]["full_name"] == REPO)
    check(pr["base"]["ref"] == BASE and re.fullmatch("[0-9a-f]{40}", pr["base"]["sha"]))
    check((pr["head"]["ref"], pr["head"]["sha"]) == HEADS[number])
    labels = [item["name"] for item in pr["labels"] if item["name"].upper() in ("[A]", "[B]")]
    check(labels == ["[B]"])


def metadata(pr, run, attempt, merge, cert):
    validate_pr(pr)
    check(re.fullmatch("[1-9][0-9]{0,19}", run) and re.fullmatch("[1-9][0-9]{0,7}", attempt))
    check(re.fullmatch("[0-9a-f]{40}", merge))
    return {"repo": REPO, "number": pr["number"], "head": pr["head"]["sha"],
            "base": pr["base"]["sha"], "merge": merge, "run": run, "attempt": attempt,
            "ref": REF, "zip_sha256": SHA, "cert_sha256": digest(cert)}


def context(cert):
    env = os.environ
    check(env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_EVENT_NAME"] == "pull_request")
    check(env["GITHUB_SERVER_URL"] == "https://github.com")
    check(env["GITHUB_API_URL"] == "https://api.github.com")
    check(env.get("ZIP_SHA256", SHA) == SHA and env.get("DELIVERY_REF", REF) == REF)
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    check(event["action"] == "labeled" and event["label"]["name"] == "[B]")
    check(event["repository"]["full_name"] == REPO)
    pr = event["pull_request"]
    check(env["GITHUB_REF"] == f"refs/pull/{pr['number']}/merge")
    return metadata(pr, env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"], env["GITHUB_SHA"], cert)


def openssl(*args, raw=b""):
    return subprocess.run([OPENSSL, *args], input=raw, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=30, check=True,
                          env={"PATH": os.environ["PATH"], "LC_ALL": "C"}).stdout


def prepare(temp):
    context(b"")
    private, public = temp / "b-private", temp / "b-public"
    private.mkdir(mode=0o700)
    public.mkdir(mode=0o700)
    key = private / "recipient.key"
    try:
        cert = openssl("req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256",
                       "-days", "1", "-subj", "/CN=B", "-keyout", str(key),
                       "-addext", "keyUsage=critical,keyEncipherment")
        check(stat.S_IMODE(key.lstat().st_mode) == 0o600)
        (public / "recipient.pem").write_bytes(cert)
        (public / "run.json").write_text(json.dumps(context(cert), sort_keys=True))
    except BaseException:
        key.unlink(missing_ok=True)
        raise


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch():
    url = f"https://api.github.com/repos/{REPO}/contents/merged.cms?" + parse.urlencode({"ref": REF})
    req = request.Request(url, headers={"Accept": "application/vnd.github.raw+json",
                          "Authorization": "Bearer " + os.environ["GH_TOKEN"]}, method="GET")
    try:
        with request.build_opener(NoRedirect).open(req, timeout=15) as response:
            check(response.status == 200 and response.geturl() == url)
            raw = response.read(LIMIT + 1)
            check(0 < len(raw) <= LIMIT)
            return raw
    except error.HTTPError as exc:
        if exc.code not in (404, 429, 500, 502, 503, 504):
            raise
    except (TimeoutError, error.URLError):
        pass
    return None


def receive(temp, seconds=600):
    private, public = temp / "b-private", temp / "b-public"
    key = private / "recipient.key"
    check(not private.is_symlink() and stat.S_IMODE(private.lstat().st_mode) == 0o700)
    check(stat.S_ISREG(key.lstat().st_mode) and stat.S_IMODE(key.lstat().st_mode) == 0o600)
    try:
        cert = public / "recipient.pem"
        check(json.loads((public / "run.json").read_bytes()) == context(cert.read_bytes()))
        deadline = time.monotonic() + seconds
        previous = None
        while time.monotonic() < deadline:
            raw = fetch()
            if raw and digest(raw) != previous:
                previous = digest(raw)
                try:
                    plain = openssl("cms", "-decrypt", "-binary", "-inform", "DER",
                                    "-recip", str(cert), "-inkey", str(key), raw=raw)
                except subprocess.CalledProcessError:
                    # 지난 실행의 암호문이 남아 있으면 새 커밋을 기다린다.
                    pass
                else:
                    check(digest(plain) == SHA)
                    with (temp / "merged.zip").open("xb") as output:
                        output.write(plain)
                    print("ZIP SHA-256 verified", SHA)
                    return
            time.sleep(8)
        raise TimeoutError
    finally:
        key.unlink(missing_ok=True)


def main():
    os.umask(0o077)
    temp = Path(os.environ["RUNNER_TEMP"])
    check(temp.is_absolute() and temp.is_dir() and not temp.is_symlink())
    check(sys.argv[1:] in (["prepare"], ["receive"]))
    (prepare if sys.argv[1] == "prepare" else receive)(temp)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("B 전달 검증 실패 " + type(exc).__name__)
