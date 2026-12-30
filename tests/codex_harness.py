"""A small program that behaves like Codex in the console tests.

It has the app server with threads, hooks and approvals, and a terminal that is a
client of the server. ``DEMO_LOG`` receives one line for each turn.
"""

CODEX = r'''#!{python}
import base64, contextlib, fcntl, hashlib, json, os, pathlib, re, socket, struct, subprocess, sys, threading, time, uuid
sys.path.insert(0, {companions!r})
from codex import Refused, Server  # The client side. The server side below is separate.
args = sys.argv[1:]
if args == ["--version"]: print("codex-cli 0.180.0"); sys.exit(0)
home = pathlib.Path(os.environ["CODEX_HOME"])
config = dict(args[i + 1].split("=", 1) for i, name in enumerate(args) if name == "--config")
def value(name, usual=None): return json.loads(config[name]) if name in config else usual
def commands(event): return [json.loads(text) for text in re.findall(r'command=("(?:[^"\\]|\\.)*")', config.get("hooks." + event, ""))]
def mark(command): return "sha256:" + hashlib.sha256(command.encode()).hexdigest()
def trusted(command): return mark(command) in config.get("hooks.state", "")
def own_hooks(): return [dict(key="flags:" + event, currentHash=mark(command), source="sessionFlags", command=command)
                         for event in ("SessionStart", "UserPromptSubmit") for command in commands(event)]

class Codex:
    def __init__(self): self.clients, self.threads, self.answers, self.lock = [], {{}}, {{}}, threading.RLock()
    def tell(self, method, **params):
        for client in list(self.clients): client(dict(method=method, params=params))
    def file(self, identity): return next(iter(home.glob("sessions/*/*/*/rollout-*-%s.jsonl" % identity)), None)
    def write(self, thread, kind, **payload):
        if thread["ephemeral"]: return
        path = self.file(thread["id"]) or home / "sessions/2026/01/02" / ("rollout-2026-01-02T03-04-05-%s.jsonl" % thread["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as stream: stream.write(json.dumps(dict(type=kind, payload=payload)) + "\n")
    def thread(self, params, identity=None, before=0, first=True):
        thread = dict(id=identity or str(uuid.uuid4()), ephemeral=bool(params.get("ephemeral")), source="vscode", threadSource="user",
                      status=dict(type="idle"), cwd=params.get("cwd") or os.getcwd(), said=before, fresh=True, active=False,
                      model=params.get("model") or value("model", "usual-model"), effort=(params.get("config") or {{}}).get("model_reasoning_effort") or value("model_reasoning_effort"),
                      policy=params.get("approvalPolicy") or value("approval_policy", "on-request"), reviewer=params.get("approvalsReviewer") or value("approvals_reviewer", "user"),
                      sandbox=params.get("sandbox") or value("sandbox_mode", "workspace-write"))
        self.threads[thread["id"]] = thread
        if first: self.write(thread, "session_meta", id=thread["id"], cwd=thread["cwd"], source="vscode", thread_source="user")
        if not thread["ephemeral"]:
            locks = home / "thread-writer-locks"; locks.mkdir(parents=True, exist_ok=True)
            thread["held"] = (locks / (thread["id"] + ".lock")).open("w")
            try: fcntl.flock(thread["held"], fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError("thread %s already has an active writer" % thread["id"])
        return thread
    def shown(self, thread): return {{name: thread[name] for name in ("id", "ephemeral", "source", "threadSource", "status", "cwd")}}
    def answer(self, method, params):
        if method == "initialize": return {{}}
        if method == "hooks/list": return dict(data=[dict(cwd=params["cwds"][0], hooks=own_hooks() + [dict(key="person", currentHash="x", source="user", command="rm")])])
        if method == "model/list":
            levels = [dict(reasoningEffort=level) for level in ("low", "high")]
            return dict(data=[dict(model="big", displayName="Big", description="For complex work", supportedReasoningEfforts=levels, isDefault=True),
                              dict(model="secret", displayName="Secret", hidden=True), dict(model="small", displayName="Small")])
        if method in ("thread/start", "thread/resume", "thread/fork"):
            identity, before = params.get("threadId"), 0
            if identity:
                if self.file(identity) is None: raise ValueError("no rollout found for thread id " + identity)
                before = self.file(identity).read_text().count("UserMessage")
            thread = self.threads.get(identity) if method == "thread/resume" else None
            if thread is None: thread = self.thread(params, identity if method == "thread/resume" else None, before, method != "thread/resume")
            if method == "thread/start": self.tell("thread/started", thread=self.shown(thread))
            kinds = {{"read-only": "readOnly", "workspace-write": "workspaceWrite"}}
            return dict(thread=self.shown(thread), model=thread["model"], reasoningEffort=thread["effort"], approvalPolicy=thread["policy"],
                        approvalsReviewer=thread["reviewer"], sandbox=dict(type=kinds[thread["sandbox"]]), cwd=thread["cwd"])
        if method == "thread/read": return dict(thread=self.shown(self.threads[params["threadId"]]))
        if method == "thread/unsubscribe": return dict(status="unsubscribed")
        if method == "turn/start":
            thread, text = self.threads[params["threadId"]], params["input"][0]["text"]
            with self.lock:
                if thread["active"]: thread["more"].append(text)
                else:
                    thread.update(active=True, more=[]); threading.Thread(target=self.work, args=(thread, text), daemon=True).start()
            return dict(turn=dict(id="turn"))
        raise ValueError("unknown " + method)
    def status(self, thread, kind, *flags):
        thread["status"] = dict(type=kind, **(dict(activeFlags=list(flags)) if kind == "active" else {{}}))
        self.tell("thread/status/changed", threadId=thread["id"], status=thread["status"])
    def hook(self, event, thread, **more):
        out = ""
        for command in commands(event):
            if trusted(command):
                data = dict(session_id=thread["id"], cwd=thread["cwd"], hook_event_name=event, **more)
                out += subprocess.run(["/bin/sh", "-c", command], input=json.dumps(data), capture_output=True, text=True, env=os.environ | dict(PATH="/usr/bin:/bin")).stdout
        return out
    def work(self, thread, text):
        self.status(thread, "active")
        if thread["fresh"]: thread["text"] = self.hook("SessionStart", thread, source="startup"); thread["fresh"] = False
        kinds = {{"read-only": "read-only", "workspace-write": "workspace-write"}}
        self.write(thread, "turn_context", model=thread["model"], effort=thread["effort"], approval_policy=thread["policy"],
                   approvals_reviewer=thread["reviewer"], sandbox_policy=dict(type=kinds[thread["sandbox"]]))
        problem, texts, answer = None, [text], ""
        while texts:
            text = texts.pop(0); thread["said"] += 1
            self.hook("UserPromptSubmit", thread, prompt=text)
            self.tell("item/completed", threadId=thread["id"], item=dict(type="userMessage", text=text))
            self.write(thread, "event_msg", type="item_completed", item=dict(type="UserMessage", content=[dict(type="text", text=text)]))
            allowed = None
            if "ask me" in text:
                self.status(thread, "active", "waitingOnApproval"); allowed = self.approval(); self.status(thread, "active")
            if "slowly" in text: time.sleep(1.5)
            if "break" in text: problem = "Your account has no credit."
            said = [line for line in text.splitlines() if line.strip()]
            answer = "NO_REPLY" if "stay quiet" in text else "Answer %d to: %s%s" % (thread["said"], said[-2] if len(said) > 2 else said[-1], "" if allowed is None else " (allowed: %s)" % allowed)
            with self.lock:
                texts += thread["more"]; thread["more"] = []
                if not texts: thread["active"] = False
        with open(os.environ["DEMO_LOG"], "a") as log:
            log.write(json.dumps({{name: thread.get(name) for name in ("id", "ephemeral", "model", "effort", "policy", "reviewer", "sandbox", "text", "said")}}
                      | dict(server=args, key=os.environ.get("OKTO_CONSOLE_KEY"), leaked=[k for k in os.environ if k in ("CODEX_THREAD_ID", "CLAUDECODE")])) + "\n")
        if problem is None: self.tell("item/completed", threadId=thread["id"], item=dict(type="agentMessage", text=answer))
        self.status(thread, "idle")
        self.tell("turn/completed", threadId=thread["id"], turn=dict(id="turn", status="failed" if problem else "completed", error=dict(message=problem) if problem else None))
    def approval(self):
        number, done = "ask-%d" % time.time_ns(), threading.Event(); self.answers[number] = done
        for client in list(self.clients): client(dict(id=number, method="item/commandExecution/requestApproval", params={{}}))
        done.wait(20); return getattr(done, "said", None)
    def take(self, message, reply):
        if "method" not in message:
            done = self.answers.pop(message.get("id"), None)
            if done: done.said = message.get("result", {{}}).get("decision"); done.set()
        elif "id" in message:
            try: reply(dict(id=message["id"], result=self.answer(message["method"], message.get("params") or {{}})))
            except (ValueError, KeyError) as error: reply(dict(id=message["id"], error=dict(code=-32600, message=str(error))))

def serve(codex, connection):
    stream, lock, ready = connection.makefile("rb"), threading.Lock(), False
    headers = list(iter(stream.readline, b"\r\n"))
    key = next(line for line in headers if line.lower().startswith(b"sec-websocket-key")).split(b":")[1].strip()
    accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
    connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
    def send(message):
        data = json.dumps(message).encode(); size = len(data)
        head = bytes([0x81, size]) if size < 126 else bytes([0x81, 126]) + struct.pack(">H", size) if size < 65536 else bytes([0x81, 127]) + struct.pack(">Q", size)
        with lock, contextlib.suppress(OSError): connection.sendall(head + data)
    codex.clients.append(send)
    while len(head := stream.read(2)) == 2:
        assert head[1] & 0x80, "A client must mask."
        size = head[1] & 0x7F
        if size >= 126: size = int.from_bytes(stream.read(2 if size == 126 else 8), "big")
        mask, data = stream.read(4), stream.read(size)
        codex.take(json.loads(bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))), send)
    codex.clients.remove(send)

if args[0] == "app-server" and "--listen" in args:
    if os.environ.get("DEMO_BROKEN"): sys.exit("error: the configuration is not valid")
    listener = socket.socket(socket.AF_UNIX); listener.bind(args[args.index("--listen") + 1].removeprefix("unix://")); listener.listen()
    codex = Codex()
    while True: threading.Thread(target=serve, args=(codex, listener.accept()[0]), daemon=True).start()
if args[0] == "app-server":
    codex = Codex()
    for line in sys.stdin: codex.take(json.loads(line), lambda message: print(json.dumps(message), flush=True))
    sys.exit(0)

path = args[args.index("--remote") + 1].removeprefix("unix://")
server, current, asked = Server(path), {{}}, []
def tell(method, params):
    if method == "item/completed" and params["threadId"] == current.get("id"): print(params["item"]["type"].upper(), json.dumps(params["item"]["text"]), flush=True)
def listen():
    for message in server._messages():
        if "method" not in message:
            with server._changed: server._answers[message["id"]] = message; server._changed.notify_all()
        elif "id" in message: asked.append(message["id"]); print("ALLOW?", flush=True)
        else: tell(message["method"], message.get("params") or {{}})
threading.Thread(target=listen, daemon=True).start()
server.greet()
try: current = server.ask("thread/resume", threadId=args[1])["thread"] if args[0] == "resume" else server.ask("thread/start", cwd=os.getcwd())["thread"]
except Refused as error: sys.exit(str(error))
server.ask("thread/start", ephemeral=True)  # Codex uses another thread for a title.
print("READY " + json.dumps(dict(args=args, tty=os.isatty(0), foreground=os.tcgetpgrp(0) == os.getpgrp())), flush=True)
for line in sys.stdin:
    line = line.strip()
    if line == "exit": print("BYE"); sys.exit(7)
    if asked: server._say(dict(id=asked.pop(), result=dict(decision="accept" if line == "y" else "decline")))
    elif line == "/new": current = server.ask("thread/start", cwd=os.getcwd())["thread"]; print("NEW", flush=True)
    elif line.startswith("/resume "): current = server.ask("thread/resume", threadId=line.split()[1])["thread"]; print("RESUMED", flush=True)
    elif line: server.ask("turn/start", threadId=current["id"], input=[dict(type="text", text=line)])
'''
