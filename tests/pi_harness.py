"""A small program that behaves like Pi in the console tests.

It opens the conversation with the given identity or creates it, and writes the
history file with the first message. ``DEMO_LOG`` receives one line for each start.
"""

PI = r'''#!{python}
import json, os, pathlib, sys
args = sys.argv[1:]
if args == ["--version"]: print("1.12.0"); sys.exit(0)
def option(name): return args[args.index(name) + 1] if name in args else None
session = option("--session-id")
folder = pathlib.Path(os.environ["PI_CODING_AGENT_DIR"], "sessions", "--shop--")
with open(os.environ["DEMO_LOG"], "a") as log: log.write(json.dumps(dict(id=session, args=args)) + "\n")
def answer(text):
    if session is None: return "Answer 0 to: " + text
    path = next(iter(folder.glob("*_%s.jsonl" % session)), None) or folder / ("2026-01-02T03-04-05_%s.jsonl" % session)
    folder.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a") as stream:
        for row in [dict(type="session", id=session, cwd=os.getcwd())] * new + [
                dict(type="message", message=dict(role="user", content=[dict(type="text", text=text)]))]:
            stream.write(json.dumps(row) + "\n")
    return "Answer %d to: %s" % (path.read_text().count('"role": "user"'), (text.splitlines()[-3:] or [""])[0])
if "--print" in args: print(answer(sys.stdin.read())); sys.exit(0)
print("READY", flush=True)
for line in sys.stdin:
    print(answer(line.strip()), flush=True)
'''
