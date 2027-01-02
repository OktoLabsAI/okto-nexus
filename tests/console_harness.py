"""A small program that behaves like Claude Code in the console tests.

It owns the terminal, keeps a history file after the first message, refuses to
resume an unknown conversation and answers one request with ``--print``.
"""

from dataclasses import fields

from nexus_connector_core.console import harness
from nexus_connector_core.console.harness import Launch

from okto_nexus.domain.agent_console import system_text


def harness_arguments(profile, session, *, extension=None, turn=False, tools=False, readable=(), **more):
    """What a harness gets for this agent. The identities in the tests are shorter than real ones."""
    given = dict(agent_id=profile.agent_id, harness=profile.harness, folder="/", session=session, turn=turn, tools=tools,
                 readable=tuple(readable), model=profile.model, thinking=profile.thinking,
                 permission_mode=profile.permission_mode, resume=False, copied_from=None, received=None, only_nexus=False,
                 system=system_text(profile, stateless=session is None, turn=turn, tools=tools)) | more
    launch = object.__new__(Launch)
    for field in fields(Launch):
        object.__setattr__(launch, field.name, given[field.name])
    return harness.harness_arguments(launch, extension=extension)


HARNESS = r'''#!{python}
import json, os, pathlib, signal, subprocess, sys, threading, time
args = sys.argv[1:]
if args == ["--version"]:
    print(os.environ.get("DEMO_VERSION", "2.1.358") + " (Claude Code)"); sys.exit(0)
root = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"], "projects", "demo")
if args[:2] == ["--print", "--input-format"]:  # Questions about the installation.
    request = json.loads(sys.stdin.readline())
    if os.environ.get("DEMO_SILENT"): time.sleep(60)
    print("not json"); print(json.dumps(dict(type="system")))
    models = [dict(value="default", displayName="Default", supportedEffortLevels=["low", "high"]),
              dict(value="opus", displayName="Opus 5.6", description="For complex work", supportedEffortLevels=["low", "max"]),
              dict(value="claude-old-1", displayName="Old 1", overflow=True, supportsThinkingOff=True),
              dict(value="--not a model", displayName="Bad")]
    print(json.dumps(dict(type="control_response", response=dict(subtype="success", request_id=request["request_id"],
          response=dict(models=models, account=dict(email="person@example.test")))), ensure_ascii=False), flush=True); time.sleep(60)
def said(text): return json.dumps(dict(type="user", message=dict(role="user", content=text))) + "\n"
def talked(path): return path.exists() and '"type": "user"' in path.read_text()
def refuse(text): print(text, file=sys.stderr); sys.exit(1)
def copied():  # --resume OLD --fork-session --session-id NEW: the copy is written with its first message.
    if args[0] == "--no-session-persistence": return ""
    fork = "--fork-session" in args
    old, new = root / (args[1] + ".jsonl"), root / (args[4 if fork else 1] + ".jsonl")
    if args[0] == "--resume" and not talked(old): refuse("No conversation found with session ID: " + old.stem)
    if (fork or args[0] == "--session-id") and new.exists(): refuse("Error: Session ID " + new.stem + " is already in use.")
    if not fork: return ""
    before = old.read_text()
    if "history-suppression" in before:  # Claude Code gives this mark to the copy at once, before a message.
        new.write_text(json.dumps(dict(type="history-suppression", cause="fork_inherit")) + "\n")
    args[:5] = ["--session-id", args[4]]
    return before
if args[0] == "--print":
    args = args[3:]
    before = copied()
    session = None if args[0] == "--no-session-persistence" else args[1]
    history = root / ((session or "none") + ".jsonl")
    prompt = sys.stdin.read()
    if "take long" in prompt:
        root.mkdir(parents=True, exist_ok=True); (root.parents[1] / "started").touch(); time.sleep(60)
    if "take a moment" in prompt: time.sleep(1.5)
    if "break" in prompt:
        print(json.dumps(dict(type="result", is_error=True, result="Your account has no credit."))); sys.exit(1)
    if session:
        root.mkdir(parents=True, exist_ok=True)
        with history.open("a") as stream: stream.write(before + said(prompt))
    seen = history.read_text().count('"type": "user"') if session else 0
    text = "NO_REPLY" if "stay quiet" in prompt else "Answer %d to: %s" % (seen, prompt.splitlines()[-3])
    print(json.dumps(dict(type="result", is_error=False, result=text, args=args))); sys.exit(0)
given = list(args); before = copied()
session = args[1]
history = root / (session + ".jsonl")
def size(*_):
    columns, rows = os.get_terminal_size(0)
    print("SIZE %dx%d" % (columns, rows), flush=True)
signal.signal(signal.SIGWINCH, size)
print("READY " + json.dumps(dict(args=given, tty=os.isatty(0), folder=os.getcwd(), term=os.environ["TERM"],
      leaked=[k for k in os.environ if k.startswith("OKTO_NEXUS_") or k == "CLAUDECODE"],
      key=os.environ.get("OKTO_CONSOLE_KEY"), url=os.environ.get("OKTO_CONSOLE_URL"),
      foreground=os.tcgetpgrp(0) == os.getpgrp())), flush=True)
size()
def receive():  # Claude Code runs the background hook again after each message.
    settings = json.loads(args[args.index("--settings") + 1]) if "--settings" in args else {}
    commands = [hook["command"] for group in settings.get("hooks", {}).get("Stop", []) for hook in group["hooks"] if hook.get("asyncRewake")]
    while commands:
        done = subprocess.run(["/bin/sh", "-c", commands[0]], capture_output=True, text=True)
        if done.returncode != 2: break
        print("WOKEN " + json.dumps(done.stderr), flush=True)
        if "stay in your terminal" in done.stderr:  # It works and writes its answer, but uses no tool of Nexus.
            tell("UserPromptSubmit", prompt=done.stderr); tell("Stop")
            if "Keep working" in done.stderr and "Reminder" not in done.stderr:
                def more():
                    for _ in range(20): print(".", end="", flush=True); time.sleep(.2)
                    print("WORK ENDED", flush=True); tell("PostToolUse"); tell("Stop")
                threading.Thread(target=more, daemon=True).start()
threading.Thread(target=receive, daemon=True).start()
def tell(event, **data):  # The hooks that report what the harness does.
    settings = json.loads(args[args.index("--settings") + 1]) if "--settings" in args else {}
    for group in settings.get("hooks", {}).get(event, []):
        for hook in group["hooks"]:
            if not hook.get("asyncRewake"):
                subprocess.run(["/bin/sh", "-c", hook["command"]], input=json.dumps(data | dict(hook_event_name=event)), text=True,
                               env=os.environ | dict(PATH="/usr/bin:/bin"))
def work(line):
    tell("UserPromptSubmit", prompt=line.strip())
    until = time.time() + float(os.environ.get("DEMO_WORK", "2"))
    if "ask me" in line:
        tell("PermissionRequest", tool_name="Bash"); print("ALLOW?", flush=True); sys.stdin.readline()
    while "slowly" in line and time.time() < until: print(".", end="", flush=True); time.sleep(0.2)
    if "break off" not in line: tell("Stop")
tell("SessionStart", session_id=session, cwd=os.getcwd())
for line in sys.stdin:
    history.parent.mkdir(parents=True, exist_ok=True)
    with history.open("a") as stream: stream.write(before + said(line.strip()))
    before = ""
    if line.strip() == "exit": print("BYE"); sys.exit(7)
    if line.startswith("change "):  # The person starts or chooses another conversation.
        _, session, folder = line.split()
        pathlib.Path(os.environ["OKTO_CONSOLE_SESSION"]).write_text(json.dumps(dict(session_id=session, cwd=folder)))
    work(line)
    print("SAID " + line.strip(), flush=True)
'''
