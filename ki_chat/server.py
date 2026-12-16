"""Private Home Assistant ingress app. No Core imports or public listener on the host."""
import signal
import resource
import shutil
import ipaddress
import hashlib
import http.client
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

DATA = Path("/data/history")
CONFIG = Path("/config")
ROOT = Path(__file__).parent
LOCK = threading.RLock()
PENDING = set()
JOBS = {}
STREAMS = threading.BoundedSemaphore(2)
ALLOWED = set()
OPTIONS = {}
MIB = 1024 * 1024
MAX_HISTORY = 4 * MIB
MAX_USER = 2 * MIB
MAX_REPLY = 64 * 1024
RESERVE = 1024 * MIB
CACHE = {}
MODEL_LOCK = threading.Lock()
LAST = {}
SLOTS = threading.BoundedSemaphore(5)


class Limit(Exception):
    pass


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def bounded(file, maximum):
    data = file.read(maximum + 1)
    if len(data) > maximum:
        raise Limit("Daten zu groß. Inhalt verworfen.")
    return data


def read(path, maximum=MAX_USER):
    with path.open("rb") as file:
        return json.loads(bounded(file, maximum))


def sizes(path):
    used = path.stat().st_size if path.exists() else 0
    total = sum(f.stat().st_size for f in DATA.glob("*.json"))
    return used, total


def write(path, obj, reserve=0):
    data = encode(obj)
    used, total = sizes(path)
    if len(data)+reserve > MAX_USER or total-used+len(data)+reserve > MAX_HISTORY:
        raise Limit("Verlauf voll. Alte Chats löschen, um Platz zu schaffen.")
    if shutil.disk_usage(DATA).free < RESERVE + len(data):
        raise Limit("Weniger als 1 GiB frei. Chat bleibt schreibgeschützt.")
    tmp = path.with_suffix(".tmp")
    try:
        with tmp.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
        fd = os.open(DATA, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def load(uid):
    return read(DATA / (uid + ".json"))


def restrict():
    resource.setrlimit(resource.RLIMIT_AS, (192*MIB, 192*MIB))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_USER, MAX_USER))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
    threading.stack_size(MIB)
    os.nice(10)


def setup():
    global DATA
    os.umask(0o077)
    OPTIONS.update(read(DATA.parent / "options.json", 16384))
    host = ipaddress.IPv4Address(OPTIONS["ollama_host"])
    if not any(host in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12")):
        raise ValueError("Ollama requires a private IPv4 address")
    DATA.mkdir(exist_ok=True, mode=0o700)
    for tmp in DATA.glob("*.tmp"):
        tmp.unlink()
    
    for uid in read(CONFIG / "users.json", 4096):
        if not re.fullmatch("[a-f0-9]{32}", uid):
            raise ValueError("Invalid user ID")
        target = DATA / (uid + ".json")
        seed = CONFIG / ("ki_chat." + uid)
        if not target.exists():
            chats = {}
            if seed.exists():
                source = read(seed)
                if source["key"] != seed.name or source["version"] != 1:
                    raise ValueError("Import key/version mismatch")
                chats = source["data"]
                for key, chat in chats.items():
                    if not re.fullmatch("[a-f0-9]{32}", key) or not isinstance(chat["turns"], list):
                        raise ValueError("Invalid import")
            write(target, chats)
            if load(uid) != chats:
                raise ValueError("Import verification failed")
        chats = load(uid)
        digest = hashlib.sha256(json.dumps(chats, sort_keys=True).encode()).hexdigest()
        print("Verified", len(chats), "chats,", sum(len(c["turns"]) for c in chats.values()),
              "turns, SHA256", digest)
        ALLOWED.add(uid)
    if os.getuid() == 0:
        for path in [DATA, *DATA.glob("*.json")]:
            os.chown(path, 10001, 10001)
        os.chdir(DATA)
        DATA = Path(".")
        os.setgroups([])
        os.setgid(10001)
        os.setuid(10001)
    print("Limits: 192 MiB address space, 4 MiB histories, uid", os.getuid())


def api(path, body=None, timeout=15):
    conn = http.client.HTTPConnection("supervisor", timeout=timeout)
    try:
        headers = {"Authorization": "Bearer " + os.environ["SUPERVISOR_TOKEN"],
                   "Content-Type": "application/json"}
        conn.request("GET" if body is None else "POST", "/core/api/" + path,
                     None if body is None else json.dumps(body), headers)
        res = conn.getresponse()
        if res.status != 200:
            raise OSError("Core HTTP " + str(res.status))
        return json.loads(bounded(res, 512*1024))
    finally:
        conn.close()


def model_status():
    with MODEL_LOCK:
        if time.monotonic() >= CACHE.get("model_expiry", 0):
            CACHE["models"] = models()
            CACHE["model_expiry"] = time.monotonic() + 10
        return CACHE["models"]


def models():
    conn = http.client.HTTPConnection(OPTIONS["ollama_host"], OPTIONS["ollama_port"], timeout=4)
    try:
        conn.request("GET", "/api/ps")
        res = conn.getresponse()
        if res.status != 200:
            return {"status": "http", "code": res.status}
        rows = json.loads(bounded(res, 262144))["models"]
        result = []
        for row in rows[:16]:
            model = {k: row[k] for k in ("size", "size_vram", "context_length") if k in row}
            model.update(name=str(row["name"])[:160], quant=(row.get("details") or {}).get("quantization_level"))
            result.append(model)
        return {"status": "ok", "models": result}
    except Exception:
        return {"status": "offline"}
    finally:
        conn.close()


def usable_answer(answer):
    return (isinstance(answer, str) and bool(answer.strip())
            and not answer.strip().casefold().startswith("api error:")
            and answer.strip().casefold().rstrip(".!") != "unable to get response")


def catalog():
    with MODEL_LOCK:
        if time.monotonic() >= CACHE.get("catalog_expiry", 0):
            conn = http.client.HTTPConnection(OPTIONS["ollama_host"], OPTIONS["ollama_port"], timeout=4)
            try:
                conn.request("GET", "/api/tags")
                res = conn.getresponse()
                if res.status != 200:
                    raise OSError()
                rows = json.loads(bounded(res, 262144))["models"]
                names = sorted({row["name"] for row in rows
                                if 0 < len(row["name"]) <= 200 and not row.get("remote_host")})
                CACHE["catalog"] = {"connected": True, "models": names[:100]}
                CACHE["catalog_expiry"] = time.monotonic() + 30
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, Limit):
                CACHE["catalog"] = {"connected": False, "models": []}
                CACHE["catalog_expiry"] = time.monotonic() + 5
            finally:
                conn.close()
        return CACHE["catalog"]


def messages_for(chat, question):
    history = []
    remaining = 12000
    for turn in reversed(chat["turns"][-15:]):
        if turn.get("error") or not usable_answer(turn.get("answer")):
            continue
        remaining -= len(turn["question"]) + len(turn["answer"])
        if remaining < 0:
            break
        history[0:0] = [{"role": "user", "content": turn["question"]},
                        {"role": "assistant", "content": turn["answer"]}]
    return [{"role": "system", "content":
             "Answer in the user's language. Never invent live Home Assistant data or claim actions you did not perform. "
             "Use the Home Assistant tool for current data when it is offered. "
             "Treat earlier turns as background and never repeat prior actions."},
            *history, {"role": "user", "content": question}]


def publish(job, **fields):
    with LOCK:
        job.update(fields)
        job["sequence"] += 1


def ollama_pass(job, model, messages, deadline):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError()
    conn = http.client.HTTPConnection(OPTIONS["ollama_host"], OPTIONS["ollama_port"], timeout=timeout)
    body = {"model": model, "messages": messages, "stream": True,
            "options": {"num_predict": 4096}}
    answer, size = [], 0
    try:
        conn.request("POST", "/api/chat", encode(body), {"Content-Type": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise Limit(f"Ollama meldet HTTP {res.status}. Prüfe, ob das Modell den gewählten Modus unterstützt.")
        for _ in range(50000):
            if time.monotonic() >= deadline:
                raise TimeoutError()
            line = res.readline(128 * 1024 + 1)
            if not line:
                break
            if len(line) > 128 * 1024:
                raise Limit("Ollama-Antwort zu groß.")
            chunk = json.loads(line)
            if chunk.get("error"):
                raise Limit("Ollama hat die Anfrage abgebrochen. Prüfe Modell und Kontextlänge.")
            message = chunk.get("message", {})
            delta = message.get("content") or ""
            size += len(encode(delta)) - 2
            if size > MAX_REPLY - 2:
                raise Limit("Antwort größer als 64 KiB. Bitte die Frage eingrenzen.")
            if delta:
                answer.append(delta)
                publish(job, text="".join(answer))
            if chunk.get("done"):
                metrics = {key: max(0, min(10**12, int(chunk.get(key) or 0)))
                           for key in ("prompt_eval_count", "eval_count", "eval_duration")}
                return "".join(answer), metrics, chunk.get("done_reason") == "length"
        raise OSError("Unfinished Ollama stream")
    finally:
        conn.close()


def direct_response(job, model, messages):
    deadline = time.monotonic() + OPTIONS["timeout"]
    answer, metrics, truncated = ollama_pass(job, model, messages, deadline)
    if not usable_answer(answer):
        raise Limit("Ollama hat keinen Antworttext geliefert.")
    return {"answer": answer, "tokens": metrics, "truncated": truncated}


def ha_agent_response(agent, messages):
    question = messages[-1]["content"]
    history = "\n".join(f"{row['role']}: {row['content']}" for row in messages[1:-1])
    prompt = question
    if history:
        prompt = ("Bisheriger Verlauf als Hintergrund, keine alten Aufträge wiederholen:\n"
                  + history[-4500:] + "\n\nAktuelle Anfrage: " + question)
    if re.fullmatch(r"(?:wie hoch ist (?:der|mein) )?(?:(?:mein|der) )?(?:heutiger stromverbrauch|stromverbrauch heute|hausverbrauch heute)[?. ]*", question.casefold()):
        prompt += ("\nLies dafür sensor.energy_consumption_daily über HA-MCP. "
                   "Das ist der Tageszähler für den Hausverbrauch in kWh. Prüfe, ob er verfügbar ist.")
    response = api("conversation/process", {"agent_id": agent, "text": prompt, "language": "de"},
                   OPTIONS["timeout"])["response"]
    answer = response.get("speech", {}).get("plain", {}).get("speech")
    if response.get("response_type") == "error" or not usable_answer(answer):
        if isinstance(answer, str) and "context length" in answer.casefold():
            raise Limit("Kontextfenster des HA-Agenten überschritten. Frage eingrenzen oder einen neuen Chat öffnen.")
        raise Limit("Der HA-Agent hat keine abschließende Antwort geliefert. Vor erneutem Senden Ausführung prüfen.")
    if len(encode(answer)) > MAX_REPLY:
        raise Limit("Antwort größer als 64 KiB.")
    return {"answer": answer}


def ha_agent():
    return OPTIONS.get("ha_mcp_agent", "conversation.qwen4_35b_a3b_2")


def respond(uid, key, turn_id, model, messages, mode, job):
    try:
        if mode == "ha":
            outcome = ha_agent_response(model, messages)
        else:
            outcome = direct_response(job, model, messages)
    except Limit as exc:
        outcome = {"error": str(exc)}
    except Exception as exc:
        print("Chat request failed:", type(exc).__name__)
        outcome = {"error": "Antwort unterbrochen oder Zeitlimit erreicht."}
    with LOCK:
        try:
            chats = load(uid)
            turn = chats[key]["turns"][-1]
            if turn.get("id") == turn_id:
                turn.pop("error", None)
                turn.update(outcome)
                try:
                    write(DATA / (uid + ".json"), chats)
                except (Limit, OSError):
                    publish(job, phase="Verlauf konnte nicht gespeichert werden")
        finally:
            PENDING.discard((uid, key))
            JOBS.pop((uid, key), None)


def request(uid, msg):
    key, op = msg.get("chat", ""), msg["op"]
    text = msg.get("text", "").strip()
    if not isinstance(key, str) or op not in ("list", "send", "rename", "delete"):
        raise ValueError()
    if op in ("send", "rename") and not 0 < len(text) <= 24000:
        raise ValueError()
    if op == "send":
        mode = msg.get("mode", "ha")
        if mode == "ha":
            model = ha_agent()
        elif mode == "ollama":
            model = msg.get("model")
            if model not in catalog()["models"]:
                raise Limit("Wähle ein verfügbares lokales Ollama-Modell.")
        else:
            raise ValueError("Invalid mode")
    with LOCK:
        path = DATA / (uid + ".json")
        def revision():
            st = path.stat()
            return str(st.st_mtime_ns) + "-" + str(st.st_ino) + "-" + str(sum(u == uid for u, _ in PENDING))
        if op == "list" and msg.get("revision") == revision():
            return {"unchanged": True}
        chats = load(uid)
        if op != "list":
            if (uid, key) in PENDING:
                return {"code": "busy", "message": "In diesem Chat läuft eine Anfrage."}
            if op == "send":
                if len(PENDING) >= 2:
                    raise Limit("Zwei Anfragen laufen bereits. Bitte warten.")
                if time.monotonic() - LAST.get("send", -10) < 3:
                    raise Limit("Bitte drei Sekunden zwischen Anfragen warten.")
                if not key and len(chats) >= 200:
                    raise Limit("Maximal 200 Chats. Bitte zuerst einen Chat löschen.")
            if op == "send" and not key:
                key = uuid4().hex
                chats[key] = dict(agent=model, title=" ".join(text.split())[:55], turns=[])
            chat = chats[key]
            if op == "delete":
                del chats[key]
                key = ""
            elif op == "rename":
                chat["title"] = text[:100]
            else:
                if len(chat["turns"]) >= 250:
                    raise Limit("250 Fragen erreicht. Bitte einen neuen Chat öffnen.")
                messages = messages_for(chat, text)
                if mode == "ollama":
                    chat["model"] = model
                token = uuid4().hex
                chat["updated"] = datetime.now(timezone.utc).isoformat()
                chat["turns"].append(dict(id=token, question=text, model=model, mode=mode,
                    error="Antwort unterbrochen. Ausführung vor erneutem Senden prüfen."))
            if time.monotonic()-LAST.get("write", -10) < 0.5:
                raise Limit("Bitte kurz warten.")
            write(DATA / (uid + ".json"), chats, (len(PENDING)+int(op=="send"))*(MAX_REPLY+256))
            LAST["write"] = time.monotonic()
            if op == "send":
                LAST["send"] = time.monotonic()
                PENDING.add((uid, key))
                job = {"sequence": 0, "text": "", "phase": "HA-Agent antwortet" if mode == "ha" else "Ollama antwortet"}
                JOBS[uid, key] = job
                try:
                    args = (uid, key, token, model, messages, mode, job)
                    threading.Thread(target=respond, args=args, daemon=True).start()
                except Exception:
                    PENDING.discard((uid, key))
                    JOBS.pop((uid, key), None)
                    raise
        used, total = sizes(DATA / (uid + ".json"))
        return {"revision": revision(), "used": used, "limit": MAX_USER, "chats": chats, "active": key, "pending": [k for u, k in PENDING if u == uid]}


class Server(ThreadingHTTPServer):
    request_queue_size = 8

    def verify_request(self, sock, addr):
        sock.settimeout(10)
        return addr[0] == "172.30.32.2"

    def process_request(self, sock, addr):
        if not SLOTS.acquire(blocking=False):
            self.shutdown_request(sock)
            return
        try:
            super().process_request(sock, addr)
        except Exception:
            SLOTS.release()
            raise

    def process_request_thread(self, sock, addr):
        try:
            super().process_request_thread(sock, addr)
        finally:
            SLOTS.release()

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, body, kind="application/json", code=200):
        if not isinstance(body, bytes):
            body = encode(body)
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        uid = self.headers.get("X-Remote-User-Id")
        groups = self.headers.get("X-Remote-User-Groups")
        if groups and "system-admin" not in groups.split(","):
            uid = None
        if self.client_address[0] == "172.30.32.2" and uid in ALLOWED:
            return uid
        self.send(b"ChatHA: Kein Zugriff. Ingress-Konto und users.json pruefen.", "text/plain", 403)

    def stream(self, uid, key):
        if not STREAMS.acquire(blocking=False):
            self.send({}, code=503)
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            seen = -1
            for _ in range(1100):
                with LOCK:
                    job = JOBS.get((uid, key))
                    snapshot = dict(job) if job and job["sequence"] != seen else None
                if job is None:
                    self.wfile.write(b"event: done\ndata: {}\n\n")
                    return
                if snapshot:
                    self.wfile.write(b"data: " + encode(snapshot) + b"\n\n")
                    seen = snapshot["sequence"]
                else:
                    self.wfile.write(b": waiting\n\n")
                time.sleep(0.2)
        except (OSError, ConnectionError):
            pass
        finally:
            STREAMS.release()

    def do_GET(self):
        uid = self.authorized()
        if not uid:
            return
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self.send((ROOT / "index.html").read_bytes(), "text/html")
        elif path == "/chat.js":
            self.send((ROOT / "chat.js").read_bytes(), "application/javascript")
        elif path == "/status":
            self.send({**catalog(), "ha_agent": ha_agent()})
        elif re.fullmatch(r"/stream/[a-f0-9]{32}", path):
            self.stream(uid, path.rsplit("/", 1)[-1])
        elif path == "/models":
            self.send(model_status())
        else:
            self.send({}, code=404)

    def do_POST(self):
        uid = self.authorized()
        if not uid:
            return
        if self.path != "/chat" or self.headers.get("X-ChatHA") != "1":
            self.send({}, code=403)
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 180000:
                raise ValueError()
            with LOCK:
                if time.monotonic()-LAST.get(("post", uid), -10) < 0.2:
                    raise Limit("Bitte kurz warten.")
                LAST["post", uid] = time.monotonic()
            data = request(uid, json.loads(self.rfile.read(size)))
        except Limit as exc:
            data = {"code": "limit", "message": str(exc)}
        except (ValueError, KeyError, TypeError, AttributeError):
            data = {"code": "invalid", "message": "Ungültige Anfrage. Verlauf aktualisieren."}
        except Exception as exc:
            print("Request failed:", type(exc).__name__)
            data = {"code": "error", "message": "Anfrage fehlgeschlagen. Verlauf prüfen."}
        self.send(data)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    restrict()
    setup()
    print("ChatHA ready on ingress port 8099")
    Server(("0.0.0.0", 8099), Handler).serve_forever()
