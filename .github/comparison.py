"""Only for this fork's reproducible comparison. Never runs a PR file."""

import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib import request

REPO = "jha0313/review-plugin-more-itertools"
BASE = "review-ab/base"
HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "comparison.json").read_bytes())


def require(condition):
    if not condition:
        raise ValueError("Comparison input not approved or no longer current")


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def output(key, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        print(f"{key}={value}", file=stream)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(path, data=None):
    target = f"https://api.github.com/repos/{REPO}/{path}"
    headers = {
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Content-Type": "application/json",
    }
    req = request.Request(
        target, headers=headers, data=compact(data) if data is not None else None
    )
    with request.build_opener(NoRedirect).open(req, timeout=20) as res:
        raw = res.read(2_000_001)
    require(len(raw) < 2_000_001)
    return json.loads(raw)


def check(pr, arm, initial):
    require(pr["number"] == initial["number"] and type(pr["number"]) is int)
    require(pr["state"] == "open" and pr["draft"] is False)
    for side in ("base", "head"):
        require(pr[side]["repo"]["full_name"] == REPO)
        require(re.fullmatch("[0-9a-f]{40}", pr[side]["sha"]))
        require(pr[side]["sha"] == initial[side]["sha"])
        require(pr[side]["ref"] == initial[side]["ref"])
    require(pr["base"]["ref"] == BASE)
    matched = re.fullmatch(r"review-ab/" + arm.lower() + r"-([123])", pr["head"]["ref"])
    require(matched)
    case = CASES[matched[1]]
    require(
        [x["name"] for x in pr["labels"] if x["name"].upper() in ("[A]", "[B]")]
        == [f"[{arm}]"]
    )
    require(pr["title"] == case["title"])
    require(pr["body"].replace("\r\n", "\n") == case["body"])
    return case


def collect(arm):
    require(arm in ("A", "B"))
    require(os.environ["GITHUB_REPOSITORY"] == REPO)
    require(os.environ["GITHUB_EVENT_NAME"] == "pull_request")
    evt = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    require(evt["action"] == "labeled" and evt["label"]["name"] == f"[{arm}]")
    initial = evt["pull_request"]
    case = check(initial, arm, initial)
    path = "pulls/" + str(initial["number"])
    pr = api(path)
    check(pr, arm, initial)
    rows = api(path + "/files?per_page=100")
    require(len(rows) == pr["changed_files"] == len(case["blobs"]))
    require({r["filename"]: r["sha"] for r in rows} == case["blobs"])
    for row in rows:
        require(row["status"] in ("modified", "added") and row["patch"])
        added = sum(line.startswith("+") for line in row["patch"].splitlines())
        removed = sum(line.startswith("-") for line in row["patch"].splitlines())
        require((added, removed) == (row["additions"], row["deletions"]))
    require(sum(r["additions"] + r["deletions"] for r in rows) == case["lines"])
    check(api(path), arm, initial)
    patches = [{"path": r["filename"], "patch": r["patch"]} for r in rows]
    data = compact(
        {"title": pr["title"][:1000], "body": pr["body"][:6000], "patches": patches}
    )
    require(len(data) < 120_000)
    return pr, data


def file(name):
    return Path(os.environ["RUNNER_TEMP"]) / name


def save(name, data):
    with file(name).open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)


def read(name, limit):
    path = file(name)
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= limit)
    return path.read_bytes()


def prepare(arm):
    require(os.environ["HAS_OAUTH"] == "true")
    require(os.getenv("REVIEW_PROVIDER", "") in ("", "claude-oauth"))
    model = os.getenv("CLAUDE_MODEL") or "opus"
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", model))
    pr, data = collect(arm)
    if arm == "A":
        save("pr-input.json", data)
    output("model", model)
    output("input_sha256", digest(data))
    output("status", "prepared")
    print(
        "Approved head", pr["head"]["sha"], "input_sha256", digest(data), "model", model
    )


def validate(text):
    require(isinstance(text, str) and text.strip() and len(text.encode()) <= 24_000)
    require(all(c in "\t\n\r" or c.isprintable() for c in text))
    require(
        not re.search(
            r"(?i)(/Users/|/home/|[a-z]:\\Users|github_pat_|gh[pousr]_|sk-ant-|sk-[a-z0-9_-]{16,}|-----BEGIN|bearer\s|[\w.+-]+@[\w.-]+\.[a-z]{2,}|[\w-]{32,}\.[\w-]{16,}\.)",
            text,
        )
    )
    return text


class FinishAError(Exception):
    """Carry only a fixed finish-stage code to the CLI."""


def finish():
    try:
        stage = "FINISH_A_OUTPUT_FILE"
        raw = read("claude-execution-output.json", 8_000_000)
        stage = "FINISH_A_RESULT_JSON"
        messages = json.loads(raw)
        stage = "FINISH_A_RESULT_SHAPE"
        require(isinstance(messages, list) and all(isinstance(m, dict) for m in messages))
        (final,) = [m for m in messages if m.get("type") == "result"]
        require(
            final is messages[-1]
            and final["subtype"] == "success"
            and final["is_error"] is False
        )
        stage = "FINISH_A_PERMISSION"
        require(not final.get("permission_denials"))
        stage = "FINISH_A_TOOL_TRACE"
        require(
            not any(
                block.get("type") == "tool_use"
                for msg in messages
                if msg.get("type") == "assistant"
                for block in msg["message"]["content"]
            )
        )
        stage = "FINISH_A_SAFE_TEXT"
        data = validate(final["result"]).encode()
        stage = "FINISH_A_WRITE"
        save("baseline.txt", data)
        output("review_sha256", digest(data))
    except Exception:
        raise FinishAError(stage) from None


def publish(arm):
    pr, data = collect(arm)
    require(os.environ["INPUT_SHA256"] == digest(data))
    print("Verified head", pr["head"]["sha"], "input_sha256", digest(data))
    if arm == "B":
        return  # The installed publisher handles the team review.
    raw = read("validated/baseline.txt", 24_000)
    require(digest(raw) == os.environ["REVIEW_SHA256"])
    text = validate(raw.decode())
    marker = "<!-- baseline:" + pr["head"]["sha"] + " -->"
    path = "issues/" + str(pr["number"]) + "/comments"
    prior = api(path + "?per_page=100")
    require(len(prior) < 100)
    if any(
        c["user"]["login"] == "github-actions[bot]"
        and c["body"].endswith("\n" + marker)
        for c in prior
    ):
        return
    inert = html.escape(text.replace("@", "＠"), quote=False)
    body = "<pre>" + inert + "</pre>\n" + marker
    require(len(body.encode()) <= 60_000)
    check(api("pulls/" + str(pr["number"])), arm, pr)
    api(path, {"body": body})


if __name__ == "__main__":
    try:
        phase, arm = sys.argv[1:]
        if phase == "prepare":
            prepare(arm)
        elif phase == "finish" and arm == "A":
            finish()
        elif phase == "publish":
            publish(arm)
        else:
            raise ValueError
    except FinishAError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Review comparison was not authorized, complete or current.")
