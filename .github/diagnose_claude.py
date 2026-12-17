"""실패한 공식 Action의 로컬 기록에서 고정된 진단 코드만 남겨요."""

import json
import os
from pathlib import Path
import re

CATEGORIES = (
    ("billing", r"credit balance|payment required|billing|out of credits|insufficient (?:credits|funds)"),
    ("auth", r"\b401\b|unauthorized|authentication_error|invalid (?:api key|token)|not logged in|please (?:run )?/?login|oauth.{0,60}(?:expired|invalid|revoked)"),
    ("permission", r"\b403\b|permission[_ ](?:denied|error)|forbidden|not allowed|access denied"),
    ("quota", r"\b429\b|rate[_ ]limit|quota|usage limit|too many requests|hit your limit"),
    ("cli_args", r"unknown (?:option|argument|flag)|invalid (?:option|argument|flag)|requires an argument"),
    ("model", r"model.{0,50}(?:unavailable|not found|does not exist)|invalid model"),
    ("network", r"econn(?:refused|reset)|enotfound|timed? ?out|connection error"),
    ("provider", r"\b50[0234]\b|\b529\b|overloaded|server_error"),
    ("turn_limit", r"error_max_turns"),
    ("schema", r"error_max_structured_output_retries"),
)


def classify(events):
    result, = [event for event in events if event.get("type") == "result"]
    if result.get("is_error") is False and result.get("subtype") == "success":
        return "sdk_success"
    fields = [result.get(k) for k in ("subtype", "result", "errors", "error")]
    for event in events:
        if event.get("type") == "assistant" and event.get("error"):
            fields.append(event["error"])
            fields.extend(b.get("text") for b in event["message"]["content"] if b.get("type") == "text")
    text = json.dumps(fields, ensure_ascii=False).lower()
    return next((code for code, regex in CATEGORIES if re.search(regex, text)), "unclassified_error")


def report():
    try:
        path = Path(os.environ["RUNNER_TEMP"]) / "claude-execution-output.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
            return "no_execution_file"
        return classify(json.loads(path.read_bytes()))
    except Exception:
        return "no_usable_result"


if __name__ == "__main__":
    print("Claude SDK diagnostic:", report())
