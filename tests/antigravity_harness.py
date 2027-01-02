"""A small program that behaves like Antigravity in the console tests.

It draws its own prompt in raw mode, tells its state to the title command, runs
the hooks of each folder and copies a conversation only with /fork.
"""

ANTIGRAVITY = r'''#!{python}
import fcntl, json, os, pathlib, shutil, sqlite3, subprocess, sys, threading, time, tty, uuid
args = sys.argv[1:]
if args == ["--version"]: print("1.6.5"); sys.exit(0)
if args == ["models"]:
    print("gemini-4-neon-low\tGemini Neon (Low)\ngemini-4-neon-high\tGemini Neon (High)\ngemini-solo\tGemini Solo"); sys.exit(0)
home = pathlib.Path.home() / ".gemini" / "antigravity-cli"
def log(identity): return home / "brain" / identity / ".system_generated" / "logs" / "transcript.jsonl"
def saved(identity): return home / "conversations" / (identity + ".db")
if args[:2] == ["conversations", "clean"]: saved(args[3]).unlink(); sys.exit(0)
def option(name): return args[args.index(name) + 1] if name in args else None
folder = pathlib.Path(option("--add-dir"), ".agents")
settings = json.loads(option("--settings") or "{{}}")
hooks = json.loads((folder / "hooks.json").read_text())["okto-nexus"]
def run(command, data):
    return subprocess.run(["/bin/sh", "-c", command], input=json.dumps(data), capture_output=True, text=True).stdout
def hook(event, **data):
    handlers = hooks[event][0]["hooks"] if event == "PreToolUse" else hooks[event]
    return json.loads(run(handlers[0]["command"], data | dict(hookEventName=event)) or "{{}}")
def write(identity, text, terminal=True):
    saved(identity).parent.mkdir(parents=True, exist_ok=True); saved(identity).touch(); log(identity).parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(type="USER_INPUT", source="USER_EXPLICIT", content="<USER_REQUEST>\n%s\n</USER_REQUEST>\n<ADDITIONAL_METADATA>" % text),
            dict(type="PLANNER_RESPONSE", source="MODEL", model="%s-%s" % (option("--model") or "gemini-solo", option("--effort") or "low"))]
    with log(identity).open("a") as stream: stream.write("".join(json.dumps(row) + "\n" for row in rows))
    with sqlite3.connect(home / "conversation_summaries.db", timeout=5) as database:
        database.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id PRIMARY KEY, title, preview, workspace_uris, non_top_level)")
        database.execute("INSERT OR IGNORE INTO conversation_summaries VALUES (?, '', ?, ?, ?)", (identity, text, json.dumps(["file://" + os.getcwd(), "file://" + str(folder.parent)]), int(not terminal)))
def answer(identity, text):
    said = [line for line in text.splitlines() if line.strip()]
    if "stay quiet" in text: return "NO_REPLY"
    return "Answer %d to: %s" % (log(identity).read_text().count("USER_INPUT"), next((said[n - 1] for n, line in enumerate(said) if n and line.startswith("(sender: ")), said[-2] if len(said) > 2 else said[-1]))
def note(identity, **more):
    rule = folder / "rules" / "okto-nexus.md"
    with open(os.environ["DEMO_LOG"], "a") as stream:
        stream.write(json.dumps(dict(id=identity, args=args, rule=rule.read_text() if rule.exists() else None, servers=json.loads((folder / "mcp_config.json").read_text())["mcpServers"],
                                     key=os.environ.get("OKTO_CONSOLE_KEY"), leaked=[k for k in os.environ if k.startswith("ANTIGRAVITY_")], **more)) + "\n")

current = option("--conversation")
if current and not saved(current).exists(): sys.exit("Error: conversation %s was not found" % current)
if option("--output-format"):
    text = json.loads(sys.stdin.readline())["message"]["content"]
    identity = current or str(uuid.uuid4())
    print(json.dumps(dict(event="init", conversation_id=identity)), flush=True)
    write(identity, text, terminal=False); hook("PreInvocation", conversationId=identity, lastUserInput=text); note(identity)
    result = dict(conversation_id=identity, status="ERROR", error="Your account has no credit.") if "break" in text else dict(conversation_id=identity, status="SUCCESS", response=answer(identity, text))
    print(json.dumps(dict(event="result", result=result))); sys.exit(1 if "break" in text else 0)

state, pending, held, line, panel, busy, key = "authenticating", False, None, "", None, threading.Lock(), threading.Event()
def show(*words): print(*words, end="\r\n", flush=True)
def tell(new=None, asks=False):
    global state, pending
    state, pending = new or state, asks
    run(settings["title"]["command"], dict(conversation_id=current or "", agent_state=state, tool_confirmation_pending=pending, cwd=os.getcwd()))
def hold():
    global held
    (home / "presence").mkdir(parents=True, exist_ok=True); held = (home / "presence" / (current + ".lock")).open("w"); fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
def work(text):
    global current
    if current is None: current = str(uuid.uuid4()); hold()
    write(current, text); tell("working"); show("USER", json.dumps(text)); waiting = [text]
    while waiting:
        text = waiting.pop(0)
        for part in range(2 if "slowly" in text else 1):
            more = hook("PreInvocation", conversationId=current, lastUserInput=text if part == 0 else "", invocationNum=part)
            for step in more.get("injectSteps", []): write(current, step["userMessage"]); show("INJECTED", json.dumps(step["userMessage"])); waiting.append(step["userMessage"])
            if "slowly" in text: time.sleep(1.2)
        for name, given in (("mcp_okto-nexus-agent_agent_list", {{}}), ("call_mcp_tool", dict(ServerName="okto-nexus-agent")), ("call_mcp_tool", dict(ServerName="other")), *(("read_file", dict(Path=part)) for part in text.split() if part.startswith("/"))) if "use tools" in text else ():
            show("TOOL", name, json.dumps(given), json.dumps(hook("PreToolUse", toolCall=dict(name=name, args=given))))
        if "ask me" in text: key.clear(); tell("tool_use", asks=True); show("ALLOW?"); key.wait(15); tell("working"); show("ALLOWED", key.said)
        show(answer(current, text))
    note(current); tell("idle")
def submit(text):
    global current, panel
    if text == "/fork":
        old, current = current, str(uuid.uuid4()); hold(); write(current, "copy"); shutil.copy(log(old), log(current)); show("FORKED"); tell()
    elif text == "/mcp":
        panel = "mcp"; show("MCP PANEL"); server = json.loads((folder / "mcp_config.json").read_text())["mcpServers"]["okto-nexus-agent"]
        run(" ".join([server["command"], *server["args"][:-1], server["args"][-1].replace("nexus_tools", "antigravity_hook"), "Tools"]), {{}})
    elif text == "/clear": current = None; show("CLEARED"); tell()
    elif text: threading.Thread(target=work, args=(text,), daemon=True).start()
tty.setraw(0)
show("READY", json.dumps(dict(args=args, tty=os.isatty(0), size=list(os.get_terminal_size(0)))))
tell()
if os.environ.get("DEMO_TRUST"):
    tell("initializing"); show("Do you trust this folder?"); chosen = os.read(0, 100)
    if chosen != b"\r": sys.exit(3)
if current: hold()
tell("idle")
if current: show("HISTORY", log(current).read_text().count("USER_INPUT"))
data, pasted = b"", False
while True:
    data += os.read(0, 4096)
    while data:
        if data.startswith(b"\x1b[200~"): pasted, data = True, data[6:]
        elif data.startswith(b"\x1b[201~"): pasted, data = False, data[6:]
        elif data[:1] == b"\x1b": panel, data = None, data[1:]; show("ESC")
        elif pending: key.said = data[:1].decode(); data = data[1:]; key.set()
        elif panel: show("KEY IN PANEL", repr(data)); data = b""
        elif data[:1] == b"\x7f": line, data = line[:-1], data[1:]
        elif data[:1] == b"\r" and not pasted:
            data, text, line = data[1:], line, ""
            if text == "exit": show("BYE"); sys.exit(7)
            submit(text)
        else:
            size = max(1, next((i for i, byte in enumerate(data) if byte in (13, 27, 127) and not (pasted and byte == 13)), len(data)))
            line, data = line + data[:size].decode(), data[size:]
'''
