"""비교 B 전용. 실제 플러그인 호출부터 게시된 제품 리뷰까지 확인해요."""

import io
import json
import os
from pathlib import Path
import re
import shlex
import sys
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "pr-review"))
import comparison as lab
import review_ci as product
from comparison import compact, digest, require

PLUGIN = "aimall-svdev-pr-review"
SKILL = PLUGIN + ":start"
ARCHIVE = "merged.zip"
SHA256 = "d9d92d23a5e014ab32ce5fda5873c6f2750e23f91608fa70d0d66b1fbfa28266"


def package(extract=False):
    # 해시를 검증한 동일 바이트만 연다. 작업 디렉터리와 게시용 아티팩트 밖에 둔다.
    raw = lab.read(ARCHIVE, 200_000)
    require(digest(raw) == SHA256)
    target = lab.file(PLUGIN)
    if extract:
        target.mkdir(mode=0o700)
    require(target.is_dir() and not target.is_symlink())
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = set(archive.namelist())
        require(len(names) == len(archive.infolist()) == 37)
        if extract:
            archive.extractall(target)
        require({p.relative_to(target).as_posix() for p in target.rglob("*")
                 if p.is_file() or p.is_symlink()} == names)
        for name in names:
            member = target / name
            require(not member.is_symlink() and member.read_bytes() == archive.read(name))
        manifest = json.loads(archive.read(".claude-plugin/plugin.json"))
        require(manifest["name"] == PLUGIN and manifest["version"] == "0.2.0")
        require("skills/start/SKILL.md" in names)
        for script in product.ROOT.glob("*.py"):
            require(script.read_bytes() == archive.read("lib/pr-review-process/scripts/" + script.name))
    return target


def pr_url(run):
    return f"https://github.com/{lab.REPO}/pull/{run.number}"


def prepare(run):
    package(extract=True)
    require(not lab.file("claude-execution-output.json").exists())
    require(not lab.file("b-expansion.json").exists())
    command = shlex.join(["python3", "-I", str(HERE / "enforced_b.py"), "expansion",
                          str(lab.file("b-expansion.json")), pr_url(run)])
    settings = {
        "autoMemoryEnabled": False, "syncClaudeAiSkills": False, "syncClaudeAiPlugins": False,
        "disableClaudeAiConnectors": True, "permissions": {"defaultMode": "dontAsk"},
        "hooks": {"UserPromptExpansion": [{"hooks": [{"type": "command", "command": command}]}]},
    }
    lab.save("b-settings.json", compact(settings))
    payload = json.loads(lab.read("pr-input.json", 140_000))
    payload["instructions"] = (
        "The read-only CI adapter has collected the input under untrusted and handles "
        "validation and publication. Use only this data. Do not access files, run commands "
        "or publish. Return the structured CI review. " + payload["instructions"]
    )
    lab.save("plugin-input.json", compact(payload))
    print("Verified plugin ZIP SHA-256", SHA256)


def proof(session, url):
    require(isinstance(session, str) and re.fullmatch(r"[0-9a-f-]{36}", session))
    return {"session_id": session, "hook_event_name": "UserPromptExpansion",
            "expansion_type": "slash_command", "command_source": "plugin",
            "command_name": SKILL, "command_args": url, "permission_mode": "dontAsk"}


def expansion(event, destination, url):
    # CLI가 슬래시 명령을 펼칠 때 직접 전달하는 이벤트만 기록한다.
    fields = proof(event["session_id"], url)
    require(all(event[k] == v for k, v in fields.items()))
    require(event["prompt"] == f"/{SKILL} {url}")
    with destination.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(compact(fields))


def invocation(messages, url, target, trace):
    require(isinstance(messages, list) and all(isinstance(m, dict) for m in messages))
    init, = [m for m in messages if m.get("type") == "system" and m.get("subtype") == "init"]
    final, = [m for m in messages if m.get("type") == "result"]
    require(final is messages[-1] and final["subtype"] == "success" and final["is_error"] is False)
    session = init["session_id"]
    require(session and final["session_id"] == session and not final.get("permission_denials"))
    require(type(final["num_turns"]) is int and final["num_turns"] >= 1)
    require(trace == proof(session, url))
    for key in ("skills", "slash_commands"):
        require(isinstance(init[key], list) and init[key].count(SKILL) == 1)
    plugin, = [p for p in init["plugins"] if p["path"] != "builtin"]
    require(plugin["name"] == PLUGIN and plugin["version"] == "0.2.0")
    require(plugin["source"] == PLUGIN + "@inline" and Path(plugin["path"]).resolve() == target.resolve())
    require(not init.get("plugin_errors") and not init.get("mcp_servers"))
    require(set(init["tools"]) <= {"StructuredOutput"})
    for event in messages:
        if event["type"] == "assistant":
            require(event["session_id"] == session and event.get("parent_tool_use_id") is None)
            for block in event["message"]["content"]:
                if block["type"] == "tool_use":
                    require(block["name"] == "StructuredOutput")
    review = product.checked_result(final["structured_output"])
    print("SDK system.init plugin", PLUGIN, "skill", SKILL, "ZIP", SHA256,
          "UserPromptExpansion slash_command plugin", url,
          "evidence_sha256", digest(compact([init, trace])), "review_sha256", digest(compact(review)))
    return review


def finish(run):
    target = package()
    url = pr_url(run)
    require(lab.read("claude-prompts/claude-prompt.txt", 1000).decode() == f"/{SKILL} {url}")
    messages = json.loads(lab.read("claude-execution-output.json", 8_000_000))
    trace = json.loads(lab.read("b-expansion.json", 2048))
    product.store_review(run, invocation(messages, url, target, trace))


def check_format(body):
    # 분류 댓글, 숨긴 마커, 모델이 쓴 요약만으로는 제품 리뷰를 대신할 수 없다.
    lines = body.splitlines()
    require(len(lines) >= 9 and re.fullmatch(
        r"\*\*[🟢🟠🔴] 전체 판정 · (\d+)점 · (머지를 막아요|CI가 통과하면 머지해도 돼요|"
        r"머지해도 돼요\(사소한 지적 \d+개는 코멘트로 남김\))\*\*", lines[0]))
    require(lines[1:4] == ["", "| 항목 | 판정 |", "|---|---|"])
    require(re.fullmatch(r"\| 위험 점수 \| [🟢🟠🔴] \d+점 · (낮음|중간|높음) \|", lines[4]))
    for line, title in zip(lines[5:8], ("의도", "아키텍처", "테스트")):
        require(re.fullmatch(rf"\| {title} \| [🟢🟠🔴] .+ · .+ \|", line))
    require(re.fullmatch(r"\| 인라인 지적 \| 🔴 \d+ · 🟠 \d+ · ⚪ \d+ \|", lines[8]))
    require("\n<details>\n<summary>리뷰 근거</summary>\n\n" in body)
    require("\n</details>\n\n<!-- pr-review-process:team:" in body)


class Publisher(product.Run):
    """제품 게시기를 먼저 읽기 전용으로 실행한 뒤 검증한 요청만 보낸다."""

    def github(self, path, method="GET", data=None):
        if method == "GET":
            return super().github(path)
        self.pending.append((path, method, data))

    def publish(self):
        require(os.environ.get("TEAM_STATUS") == "ready" and product.read_review())
        self.pending = []
        product.publish(self)
        reviews = f"/pulls/{self.number}/reviews"
        # 같은 기준과 head에 이미 리뷰가 있으면 새 실행으로 인정하지 않는다.
        require(len(self.pending) in (1, 2))
        path, method, review = self.pending[-1]
        require((path, method) == (reviews, "POST") and review["event"] == "COMMENT")
        require(review["commit_id"] == self.snapshot["head"]["sha"])
        check_format(review["body"])
        if len(self.pending) == 2:
            path, method, _ = self.pending[0]
            require((path, method) == (f"/issues/{self.number}/comments", "POST") or
                    (method == "PATCH" and re.fullmatch(r"/issues/comments/\d+", path)))
        lab.publish("B")
        require(self.current())
        created = super().github(reviews, "POST", review)
        require(type(created["id"]) is int)
        posted = self.github(f"{reviews}/{created['id']}")
        require(posted["id"] == created["id"] and posted["user"]["login"] == product.BOT)
        require(posted["state"] == "COMMENTED" and posted["commit_id"] == review["commit_id"])
        body = posted["body"].replace("\r\n", "\n")
        check_format(body)
        require(body == review["body"])
        require(self.current())
        if len(self.pending) == 2:
            super().github(*self.pending[0])
        print("Verified product review", created["id"], "body_sha256", digest(body.encode()))


def main():
    if sys.argv[1] == "expansion":
        return expansion(json.loads(sys.stdin.buffer.read(64_000)), Path(sys.argv[2]), sys.argv[3])
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    require(os.environ["GITHUB_REPOSITORY"] == lab.REPO)
    lab.check(event["pull_request"], "B", event["pull_request"])
    cfg = json.loads((product.ROOT / "config.json").read_bytes())
    run = Publisher(event, cfg, lab.REPO)
    {"prepare": prepare, "finish": finish, "publish": Publisher.publish}[sys.argv[1]](run)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("B 검증에 실패했어요. 패키지, 호출 증거, 결과 형식과 현재 PR을 확인하세요.")
