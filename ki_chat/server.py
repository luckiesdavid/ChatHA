"""Private Home Assistant ingress app. No Core imports or public listener on the host."""
import signal
import socket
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
import urllib.parse
from datetime import timedelta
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
CONNS = {}
STATE_LOCK = threading.Lock()
MAX_ROUNDS = 8
ACTION_DOMAINS = frozenset((
    "light", "switch", "fan", "cover", "climate", "media_player", "scene", "script", "automation",
    "input_boolean", "input_number", "input_select", "input_button", "input_text", "button",
    "number", "select", "vacuum", "humidifier", "water_heater", "siren", "valve", "timer", "counter"))
APPLY_LOCK = threading.Lock()
MAX_PROPOSALS = 3
MAX_PROPOSAL_BYTES = 16 * 1024
MAX_BACKUPS = 50
EDIT_KEYS = {"alias": "alias", "description": "description", "mode": "mode",
             "trigger": "triggers", "triggers": "triggers", "condition": "conditions", "conditions": "conditions",
             "action": "actions", "actions": "actions"}
ENTITY = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")


class Limit(Exception):
    pass


class CoreError(OSError):
    def __init__(self, status, detail=""):
        super().__init__("Core HTTP " + str(status))
        self.status, self.detail = status, detail


class Cancelled(Exception):
    def __init__(self, partial):
        super().__init__("cancelled")
        self.partial = partial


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
    atomic(path, data)


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    try:
        with tmp.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def load(uid):
    return read(DATA / (uid + ".json"))


def restrict():
    resource.setrlimit(resource.RLIMIT_AS, (256*MIB, 256*MIB))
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
    print("Limits: 256 MiB address space, 4 MiB histories, uid", os.getuid())


def api(path, body=None, timeout=15, maximum=512*1024):
    conn = http.client.HTTPConnection("supervisor", timeout=timeout)
    try:
        headers = {"Authorization": "Bearer " + os.environ["SUPERVISOR_TOKEN"],
                   "Content-Type": "application/json"}
        conn.request("GET" if body is None else "POST", "/core/api/" + path,
                     None if body is None else json.dumps(body), headers)
        res = conn.getresponse()
        if res.status != 200:
            try:
                detail = str(json.loads(bounded(res, 16384)).get("message") or "")[:300]
            except (ValueError, AttributeError, OSError, Limit, http.client.HTTPException):
                detail = ""
            raise CoreError(res.status, detail)
        return json.loads(bounded(res, maximum))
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
    status = {"open": "not applied", "applied": "applied by the user", "restored": "undone by the user"}
    decided = ["{}: {}".format(p.get("entity_id"), status.get(p.get("status"), "unclear"))
               for turn in chat["turns"][-15:] for p in turn.get("proposals") or []]
    return [{"role": "system", "content":
             "Answer in the user's language. Never invent live Home Assistant data or claim actions you did not perform. "
             "Use the Home Assistant tool for current data when it is offered. "
             "Treat earlier turns as background and never repeat prior actions."
             + (" Earlier automation proposals: " + "; ".join(decided[-10:]) + "." if decided else "")},
            *history, {"role": "user", "content": question}]


def local_now():
    """Local time of the HA instance; falls back to UTC."""
    with STATE_LOCK:
        if time.monotonic() >= CACHE.get("tz_expiry", 0):
            try:
                CACHE["tz"] = str(api("config", maximum=262144).get("time_zone") or "")
                CACHE["tz_expiry"] = time.monotonic() + 3600
            except Exception:
                CACHE["tz_expiry"] = time.monotonic() + 300
        name = CACHE.get("tz")
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(name)).strftime("%Y-%m-%d %H:%M (%A) ") + name
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M (%A) UTC")


def with_time(messages, extra=""):
    system = messages[0]["content"] + extra + " Current local time: " + local_now() + "."
    return [{"role": "system", "content": system}, *messages[1:]]


def actions_allowed():
    return OPTIONS.get("ha_tool_actions", True) is not False


def tool_specs():
    def fn(name, description, props, required):
        return {"type": "function", "function": {"name": name, "description": description, "parameters": {
            "type": "object", "properties": props, "required": required}}}
    text = {"type": "string"}
    specs = [
        fn("search_entities", "Find Home Assistant entities by words in their entity ID or friendly name. "
           "Returns entity_id, name, state and unit. Use this first when you do not know the exact entity_id.",
           {"query": dict(text, description="Search words, e.g. 'wohnzimmer licht'. May be empty when domain is set."),
            "domain": dict(text, description="Optional domain filter, e.g. light, sensor, switch, climate.")},
           ["query"]),
        fn("get_state", "Read the current state and all attributes of one entity.",
           {"entity_id": dict(text, description="Exact entity_id, e.g. sensor.living_room_temperature.")},
           ["entity_id"]),
        fn("get_history", "Read the recorded state history of one entity for the last hours. "
           "Returns sampled points plus first, last, min and max for numeric states.",
           {"entity_id": text, "hours": {"type": "number", "description": "1 to 168, default 24."}},
           ["entity_id"]),
        fn("get_automation_config", "Read the configuration of an automation or script, including blueprint inputs. "
           "Use it to find out which entities a blueprint-based automation (e.g. an NSPanel) controls or shows.",
           {"entity_id": dict(text, description="automation.* or script.* entity_id.")},
           ["entity_id"]),
    ]
    if edits_allowed():
        specs.append(fn(
            "propose_automation_change", "Propose a change to an automation. This does NOT save anything: the user sees a "
            "before/after comparison and decides. Always read the automation with get_automation_config first. "
            "Pass only the keys that change, each with its complete new value.",
            {"entity_id": dict(text, description="automation.* entity_id."),
             "changes": {"type": "object", "description": "Blueprint automation: names of blueprint inputs and new values. "
                         "Other automations: alias, description, mode, triggers, conditions or actions. "
                         "A list must be complete, including all entries that stay the same."},
             "reason": dict(text, description="One short sentence for the user: what changes and why.")},
            ["entity_id", "changes", "reason"]))
    if actions_allowed():
        specs.append(fn(
            "call_service", "Perform a Home Assistant action on entities, e.g. light.turn_on. Only call it when the user "
            "clearly asked for this action. Allowed domains: " + ", ".join(sorted(ACTION_DOMAINS)) + ".",
            {"domain": text, "service": dict(text, description="e.g. turn_on, turn_off, toggle, set_temperature."),
             "entity_id": dict(text, description="One entity_id of the same domain, or several separated by commas."),
             "data": {"type": "object", "description": "Optional extra service data, e.g. {\"brightness_pct\": 50}."}},
            ["domain", "service", "entity_id"]))
    return specs


def compact_states():
    with STATE_LOCK:
        if time.monotonic() >= CACHE.get("states_expiry", 0):
            rows = api("states", maximum=6 * MIB)
            CACHE["states"] = [(row["entity_id"], str(row.get("attributes", {}).get("friendly_name") or "")[:120],
                                str(row.get("state"))[:120],
                                str(row.get("attributes", {}).get("unit_of_measurement") or "")[:20])
                               for row in rows if isinstance(row, dict) and ENTITY.fullmatch(str(row.get("entity_id")))]
            CACHE["states_expiry"] = time.monotonic() + 5
        return CACHE["states"]


def entity_arg(value):
    value = str(value or "").strip().lower()
    if not ENTITY.fullmatch(value):
        raise ValueError("Invalid entity_id: " + value[:80])
    return value


def tool_search(args):
    words = str(args.get("query") or "").casefold().split()[:8]
    domain = str(args.get("domain") or "").strip().lower()
    hits = []
    for entity_id, name, state, unit in compact_states():
        if domain and not entity_id.startswith(domain + "."):
            continue
        haystack = (entity_id + " " + name).casefold().replace("_", " ")
        if all(word in haystack or word in entity_id for word in words):
            hits.append({"entity_id": entity_id, "name": name, "state": state, **({"unit": unit} if unit else {})})
    if not words and not domain:
        return {"error": "Give search words or a domain."}
    return {"count": len(hits), "entities": hits[:30], **({"note": "Only the first 30 shown. Refine the search."}
                                                         if len(hits) > 30 else {})}


def tool_state(args):
    entity_id = entity_arg(args.get("entity_id"))
    row = api("states/" + entity_id, maximum=256 * 1024)
    return {"entity_id": entity_id, "state": row.get("state"), "attributes": row.get("attributes"),
            "last_changed": row.get("last_changed")}


def tool_history(args):
    entity_id = entity_arg(args.get("entity_id"))
    try:
        hours = max(1.0, min(168.0, float(args.get("hours") or 24)))
    except (TypeError, ValueError):
        hours = 24.0
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    path = ("history/period/" + urllib.parse.quote(start, safe="") + "?filter_entity_id=" + entity_id
            + "&minimal_response&no_attributes")
    rows = (api(path, timeout=30, maximum=4 * MIB) or [[]])[0]
    points = [{"state": r.get("state"), "time": r.get("last_changed") or r.get("last_updated")} for r in rows]
    result = {"entity_id": entity_id, "hours": hours, "count": len(points)}
    numbers = []
    for point in points:
        try:
            numbers.append(float(point["state"]))
        except (TypeError, ValueError):
            pass
    if numbers:
        result.update(first=numbers[0], last=numbers[-1], min=min(numbers), max=max(numbers))
    step = max(1, len(points) // 60)
    result["points"] = points[::step][-60:]
    return result


def edits_allowed():
    return OPTIONS.get("ha_tool_edit_automations") is True


def config_path(domain, config_id):
    return "config/" + domain + "/config/" + urllib.parse.quote(config_id, safe="")


def read_config(entity_id):
    domain, config_id = entity_id.split(".", 1)
    if domain not in ("automation", "script"):
        raise ValueError("Only automation.* or script.* entities have a readable configuration.")
    if domain == "automation":
        config_id = str((api("states/" + entity_id, maximum=256 * 1024).get("attributes") or {}).get("id") or "")
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", config_id):
            raise ValueError("This automation has no editable configuration (e.g. defined in YAML packages).")
    config = api(config_path(domain, config_id), maximum=MIB)
    if not isinstance(config, dict):
        raise ValueError("Unexpected configuration format")
    return config_id, config


def is_blueprint(config):
    return isinstance(config.get("use_blueprint"), dict)


def tool_config(args):
    entity_id = entity_arg(args.get("entity_id"))
    _, config = read_config(entity_id)
    if is_blueprint(config):
        blueprint = config["use_blueprint"]
        return {"entity_id": entity_id, "alias": config.get("alias"), "blueprint": blueprint.get("path"),
                "input": blueprint.get("input")}
    return {"entity_id": entity_id, **config}


def fingerprint(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def edit_key(config, key):
    """Map trigger/triggers etc. to the spelling this automation already uses."""
    name = EDIT_KEYS.get(key)
    if not name:
        raise ValueError("Key not editable: " + key[:60] + ". Allowed: alias, description, mode, triggers, conditions, actions.")
    singular = name[:-1]
    return singular if name.endswith("s") and singular in config else name


def merged(config, changes):
    """Copy of config with single keys (or single blueprint inputs) replaced; everything else is kept."""
    result = json.loads(json.dumps(config))
    if is_blueprint(result):
        result["use_blueprint"]["input"] = {**(result["use_blueprint"].get("input") or {}), **changes}
    else:
        result.update(changes)
    return result


def entity_refs(value, key=""):
    if isinstance(value, dict):
        for name, item in value.items():
            yield from entity_refs(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from entity_refs(item, key)
    elif isinstance(value, str) and key not in ("action", "service") and ENTITY.fullmatch(value):
        yield value


def proposal_warnings(rows):
    warnings = []
    for row in rows:
        before, after = row.get("before"), row["after"]
        if isinstance(before, list) and isinstance(after, list) and len(after) < len(before):
            warnings.append(f"{row['key']}: {len(before)} → {len(after)} Einträge, es wird etwas entfernt.")
        if before is not None and type(before) is not type(after):
            warnings.append(f"{row['key']}: Der Wert bekommt einen anderen Datentyp.")
    refs = {ref for row in rows for ref in entity_refs(row["after"])}
    refs -= {ref for row in rows for ref in entity_refs(row.get("before"))}
    if refs:
        try:
            known = {state[0] for state in compact_states()}
            domains = {entity.split(".")[0] for entity in known}
            missing = sorted(ref for ref in refs - known if ref.split(".")[0] in domains)
            if missing:
                warnings.append("Nicht in Home Assistant gefunden: " + ", ".join(missing[:10]))
        except (OSError, ValueError, Limit, http.client.HTTPException):
            warnings.append("Ob alle Entitäten existieren, konnte nicht geprüft werden.")
    return warnings


def tool_propose(args, proposals):
    entity_id = entity_arg(args.get("entity_id"))
    if not entity_id.startswith("automation."):
        return {"error": "Only automation.* can be changed."}
    changes = args.get("changes")
    if isinstance(changes, str):
        changes = json.loads(changes)
    if not isinstance(changes, dict) or not changes:
        return {"error": "changes must be an object with the keys to change and their complete new values."}
    earlier = next((p for p in proposals if p["entity_id"] == entity_id), None)
    if not earlier and len(proposals) >= MAX_PROPOSALS:
        return {"error": f"At most {MAX_PROPOSALS} automations per question."}
    config_id, config = read_config(entity_id)
    blueprint = is_blueprint(config)
    current = (config["use_blueprint"].get("input") or {}) if blueprint else config
    # A second call for the same automation adds to the first one.
    wanted = {row["key"]: row["after"] for row in earlier["rows"]} if earlier else {}
    for key, value in changes.items():
        key = str(key)
        if value is None:
            return {"error": "Removing keys is not supported: " + key[:60]}
        if not blueprint:
            key = edit_key(config, key)
        elif not re.fullmatch(r"[\w-]{1,100}", key):
            return {"error": "Invalid blueprint input: " + key[:60]}
        structured = isinstance(current.get(key), (list, dict)) or (not blueprint and key not in ("alias", "description", "mode"))
        if structured and isinstance(value, str) and value.strip()[:1] in ("[", "{"):
            value = json.loads(value)
        if not blueprint:
            if structured and not isinstance(value, (list, dict)):
                return {"error": key + " must be a list."}
            if not structured and not isinstance(value, str):
                return {"error": key + " must be a string."}
            if key == "mode" and value not in ("single", "restart", "queued", "parallel"):
                return {"error": "Invalid mode"}
            if structured and len(json.dumps(config, ensure_ascii=False)) > 15000:
                return {"error": "This automation is too large to be changed safely here."}
        wanted[key] = value
    rows = [{"key": key, **({"before": current[key]} if key in current else {}), "after": value}
            for key, value in wanted.items() if key not in current or current[key] != value]
    if not rows:
        return {"error": "These values are already set. Nothing to change."}
    others = [p for p in proposals if p is not earlier]
    if len(encode(rows)) + sum(len(encode(p["rows"])) for p in others) > MAX_PROPOSAL_BYTES:
        return {"error": "The change is too large. Propose fewer or smaller changes."}
    proposal = {"id": uuid4().hex, "entity_id": entity_id, "config_id": config_id,
                "alias": str(config.get("alias") or entity_id)[:120], "reason": str(args.get("reason") or "")[:500],
                "base": fingerprint(config), "rows": rows, "warnings": proposal_warnings(rows), "status": "open"}
    proposals[:] = [*others, proposal]
    return {"proposed": True, "applied": False, "changed_keys": [row["key"] for row in rows],
            "warnings": proposal["warnings"],
            "note": "Nothing has been saved. The user sees a before/after comparison and must click 'Übernehmen'."}


def backup_path(proposal):
    if not re.fullmatch("[a-f0-9]{32}", str(proposal.get("id"))):
        raise ValueError("Invalid proposal")
    return DATA / "backups" / (proposal["id"] + ".json")


def save_backup(path, backup):
    path.parent.mkdir(exist_ok=True, mode=0o700)
    data = encode(backup)
    if len(data) > MAX_USER or shutil.disk_usage(DATA).free < RESERVE + len(data):
        raise Limit("Sicherung nicht möglich (Speicherplatz oder Größe). Es wurde nichts geändert.")
    atomic(path, data)
    files = sorted(path.parent.glob("*.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True)
    total = 0
    for index, file in enumerate(files):
        total += file.stat().st_size
        if index and (index >= MAX_BACKUPS or total > 16 * MIB):
            file.unlink()


def store_config(config_id, config, old):
    """Write one automation. Returns "ok", or "unclear" if the result could not be determined."""
    path = config_path("automation", config_id)
    try:
        api(path, config, 12)
        return "ok"
    except CoreError as exc:
        if 400 <= exc.status < 500:
            raise Limit("Home Assistant hat die Änderung abgelehnt (HTTP " + str(exc.status) + ")"
                        + (": " + exc.detail if exc.detail else "") + ". Es wurde nichts geändert.") from None
    except (OSError, ValueError, Limit, http.client.HTTPException):
        pass
    try:  # Connection lost or server error: look at what was actually stored.
        stored = fingerprint(api(path, timeout=8, maximum=MIB))
    except (OSError, ValueError, Limit, http.client.HTTPException):
        return "unclear"
    if stored == old:
        raise Limit("Home Assistant hat die Änderung nicht gespeichert.")
    return "ok"


def current_config(proposal):
    try:
        return api(config_path("automation", proposal["config_id"]), timeout=8, maximum=MIB)
    except (OSError, ValueError, http.client.HTTPException):
        raise Limit("Automation konnte nicht gelesen werden. Es wurde nichts geändert.") from None


def apply_proposal(proposal):
    if not edits_allowed():
        raise Limit("Das Bearbeiten von Automationen ist in der ChatHA-Konfiguration ausgeschaltet.")
    if proposal["status"] not in ("open", "restored"):
        raise Limit("Dieser Vorschlag wurde bereits übernommen.")
    path = backup_path(proposal)
    old = current_config(proposal)
    found = fingerprint(old)
    if found != proposal["base"]:
        # ChatHA may have stopped after saving but before recording it.
        if path.exists() and read(path).get("after") == found:
            return "applied"
        raise Limit("Die Automation wurde seit dem Vorschlag geändert. Bitte neu vorschlagen lassen.")
    new = merged(old, {row["key"]: row["after"] for row in proposal["rows"]})
    backup = {"entity_id": proposal["entity_id"], "config_id": proposal["config_id"],
              "saved": datetime.now(timezone.utc).isoformat(), "config": old, "after": fingerprint(new)}
    save_backup(path, backup)
    if store_config(proposal["config_id"], new, found) == "unclear":
        return "unclear"
    try:  # Home Assistant may normalise the configuration while saving.
        stored = fingerprint(current_config(proposal))
        if stored != backup["after"]:
            save_backup(path, {**backup, "after": stored})
    except (Limit, OSError):
        pass
    return "applied"


def restore_proposal(proposal):
    if proposal["status"] not in ("applied", "unclear"):
        raise Limit("Dieser Vorschlag ist nicht übernommen.")
    path = backup_path(proposal)
    if not path.exists():
        raise Limit("Die Sicherung ist nicht mehr vorhanden.")
    backup = read(path)
    found = fingerprint(current_config(proposal))
    if found == fingerprint(backup["config"]):
        return "restored"
    if found != backup["after"]:
        raise Limit("Die Automation wurde danach noch einmal geändert. Spätere Änderungen zuerst zurücknehmen.")
    return "unclear" if store_config(proposal["config_id"], backup["config"], found) == "unclear" else "restored"


def find_proposal(chats, key, proposal_id):
    for turn in chats[key]["turns"]:
        for proposal in turn.get("proposals") or []:
            if proposal.get("id") == proposal_id:
                return proposal
    raise ValueError("Unknown proposal")


def decide(uid, key, op, proposal_id):
    if not APPLY_LOCK.acquire(blocking=False):
        raise Limit("Eine andere Änderung wird gerade gespeichert. Bitte kurz warten.")
    try:
        with LOCK:
            if (uid, key) in PENDING:
                raise Limit("In diesem Chat läuft eine Anfrage. Bitte warten.")
            proposal = find_proposal(load(uid), key, proposal_id)
        # Home Assistant is contacted without holding the global lock.
        status = apply_proposal(proposal) if op == "apply" else restore_proposal(proposal)
        with LOCK:
            try:
                chats = load(uid)
                find_proposal(chats, key, proposal_id)["status"] = status
                write(DATA / (uid + ".json"), chats)
            except (Limit, OSError, KeyError, ValueError) as exc:
                print("Could not save proposal status:", type(exc).__name__)
                raise Limit("Ausgeführt (" + status + "), aber der Status konnte nicht im Verlauf gespeichert werden.") from None
    finally:
        APPLY_LOCK.release()


def tool_service(args):
    if not actions_allowed():
        return {"error": "Actions are disabled in the ChatHA configuration."}
    domain = str(args.get("domain") or "").strip().lower()
    service = str(args.get("service") or "").strip().lower()
    if domain not in ACTION_DOMAINS:
        return {"error": "Domain not allowed: " + domain[:40]}
    if not re.fullmatch("[a-z0-9_]{1,64}", service):
        return {"error": "Invalid service"}
    raw = args.get("entity_id")
    ids = [entity_arg(v) for v in (raw if isinstance(raw, list) else str(raw or "").split(","))[:10] if str(v).strip()]
    if not ids or any(not i.startswith(domain + ".") for i in ids):
        return {"error": "entity_id must belong to the domain " + domain}
    data = args.get("data") or {}
    if isinstance(data, str):
        data = json.loads(data or "{}")
    if not isinstance(data, dict) or len(encode(data)) > 2048:
        return {"error": "data must be a small JSON object"}
    data = {k: v for k, v in data.items() if k not in ("entity_id", "device_id", "area_id")}
    changed = api("services/" + domain + "/" + service, {**data, "entity_id": ids}, OPTIONS["timeout"], 1 * MIB)
    with STATE_LOCK:
        CACHE["states_expiry"] = 0
    return {"done": True, "changed": [{"entity_id": r.get("entity_id"), "state": r.get("state")}
                                      for r in (changed if isinstance(changed, list) else [])][:20]}


TOOLS = {"search_entities": tool_search, "get_state": tool_state, "get_history": tool_history,
         "get_automation_config": tool_config, "call_service": tool_service}


def describe(name, args):
    if name == "search_entities":
        return "Suche: " + " ".join(filter(None, [str(args.get("domain") or ""), str(args.get("query") or "")]))
    if name == "get_state":
        return "Zustand: " + str(args.get("entity_id"))
    if name == "get_history":
        return "Verlauf: " + str(args.get("entity_id")) + " (" + str(args.get("hours") or 24) + " h)"
    if name == "get_automation_config":
        return "Konfiguration: " + str(args.get("entity_id"))
    if name == "propose_automation_change":
        return "Vorschlag: " + str(args.get("entity_id"))
    if name == "call_service":
        return "Aktion: " + str(args.get("domain")) + "." + str(args.get("service")) + " → " + str(args.get("entity_id"))
    return "Unbekannt: " + str(name)


def run_tool(name, args, proposals=None):
    try:
        if name == "propose_automation_change" and edits_allowed() and proposals is not None:
            result = tool_propose(args, proposals)
        elif name not in TOOLS or (name == "call_service" and not actions_allowed()):
            result = {"error": "Unknown tool " + str(name)[:40]}
        else:
            result = TOOLS[name](args)
    except OSError as exc:
        result = {"error": "Home Assistant: " + (str(exc) if "Core HTTP" in str(exc) else "nicht erreichbar")}
    except (ValueError, KeyError, TypeError, Limit, http.client.HTTPException) as exc:
        result = {"error": str(exc)[:200] or type(exc).__name__}
    text = json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))
    cap = 16000 if name == "get_automation_config" else 8000
    if len(text) > cap:
        text = text[:cap] + " …(gekürzt)"
    return text


def publish(job, **fields):
    with LOCK:
        job.update(fields)
        job["sequence"] += 1


def trace(job, entry, **fields):
    """Append to the live log of intermediate steps; it is shown while waiting and never stored."""
    with LOCK:
        publish(job, log=(job.get("log", "") + entry)[-8000:], **fields)


def ollama_pass(job, model, messages, deadline, conn_key, tools=None):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError()
    conn = http.client.HTTPConnection(OPTIONS["ollama_host"], OPTIONS["ollama_port"], timeout=timeout)
    body = {"model": model, "messages": messages, "stream": True,
            "options": {"num_predict": 4096}}
    if tools:
        body["tools"] = tools
    answer, size, thinking, calls = [], 0, False, []
    with LOCK:
        if job.get("cancel"):
            raise Cancelled("")
        CONNS[conn_key] = conn
    try:
        conn.request("POST", "/api/chat", encode(body), {"Content-Type": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise Limit(f"Ollama meldet HTTP {res.status}. Prüfe, ob das Modell den gewählten Modus unterstützt.")
        for _ in range(50000):
            if job.get("cancel"):
                raise Cancelled("".join(answer))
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
            if message.get("thinking"):
                if not thinking:
                    thinking = True
                    publish(job, phase="Modell denkt nach …")
                trace(job, str(message["thinking"]))
            size += len(encode(delta)) - 2
            if size > MAX_REPLY - 2:
                raise Limit("Antwort größer als 64 KiB. Bitte die Frage eingrenzen.")
            if delta:
                answer.append(delta)
                publish(job, text="".join(answer), phase="Antwort wird geschrieben …")
            if isinstance(message.get("tool_calls"), list):
                calls.extend(c for c in message["tool_calls"] if isinstance(c, dict))
            if chunk.get("done"):
                metrics = {key: max(0, min(10**12, int(chunk.get(key) or 0)))
                           for key in ("prompt_eval_count", "eval_count", "eval_duration")}
                return "".join(answer), metrics, chunk.get("done_reason") == "length", calls
        raise OSError("Unfinished Ollama stream")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        if job.get("cancel"):
            raise Cancelled("".join(answer)) from exc
        raise
    finally:
        with LOCK:
            CONNS.pop(conn_key, None)
        conn.close()


def direct_response(job, model, messages, conn_key):
    deadline = time.monotonic() + OPTIONS["timeout"]
    try:
        answer, metrics, truncated, _ = ollama_pass(job, model, with_time(messages), deadline, conn_key)
    except Cancelled as exc:
        if not usable_answer(exc.partial):
            raise Limit("Antwort gestoppt, bevor Text kam.") from None
        return {"answer": exc.partial, "stopped": True}
    if not usable_answer(answer):
        raise Limit("Ollama hat keinen Antworttext geliefert.")
    return {"answer": answer, "tokens": metrics, "truncated": truncated}


TOOL_PROMPT = (
    " You control Home Assistant only through the given tools. Use them for every question about current or past "
    "device states, sensors or energy values, and never guess values. Search for entities when you do not know the "
    "exact entity_id. If no entity holds the requested value, calculate it from related ones, for example daily energy "
    "counters, and state the formula. Do not repeat similar searches. Perform actions only when the user asked for them, and afterwards say exactly what you did. "
    "If a tool returns an error, say so instead of claiming success.")
FINAL_PROMPT = (
    "No more tool calls are possible. Answer my question now in my language, using only the tool results above. "
    "Give the values you found with their entity IDs, calculate only from those values, and say clearly what is missing.")
EDIT_PROMPT = (
    " To change an automation, read it first and then call propose_automation_change. You cannot save changes yourself. "
    "Never say that an automation was changed; say that a proposal is waiting for the user's confirmation below the answer.")


def notes_prompt():
    """Notes about this home from the app configuration."""
    notes = OPTIONS.get("model_notes") or []
    notes = [" ".join(str(note).split()) for note in (notes if isinstance(notes, list) else [notes])]
    text = "\n".join("- " + note for note in notes if note)[:4000]
    return ("\nNotes from the user about this home. When one fits the question, use its entities and formulas directly "
            "instead of searching:\n" + text + "\n") if text else ""


def tools_response(job, model, messages, conn_key):
    deadline = time.monotonic() + OPTIONS["timeout"]
    messages = with_time(messages, TOOL_PROMPT + (EDIT_PROMPT if edits_allowed() else "") + notes_prompt())
    totals = dict.fromkeys(("prompt_eval_count", "eval_count", "eval_duration"), 0)
    used, proposals = [], []
    specs = tool_specs()
    try:
        for step in range(MAX_ROUNDS + 1):
            # Last step, or time running out: answer from what was found instead of discarding it.
            final = bool(used) and (step == MAX_ROUNDS or deadline - time.monotonic() < OPTIONS["timeout"] / 4)
            if final:
                messages.append({"role": "user", "content": FINAL_PROMPT})
                publish(job, text="", phase="Antwort wird zusammengefasst …")
            text, metrics, truncated, calls = ollama_pass(job, model, messages, deadline, conn_key, None if final else specs)
            for key in totals:
                totals[key] += metrics[key]
            if final or not calls:
                if not usable_answer(text):
                    raise Limit("Ollama hat keinen Antworttext geliefert.")
                return {"answer": text, "tokens": totals, "truncated": truncated, "tools": used,
                        **({"proposals": proposals} if proposals else {})}
            messages.append({"role": "assistant", "content": text, "tool_calls": calls})
            if text.strip():
                trace(job, "\n" + text.strip())
            for index, call in enumerate(calls):
                function = call.get("function") or {}
                name, args = str(function.get("name") or ""), function.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                if job.get("cancel"):
                    raise Cancelled("")
                if index >= 5:
                    result = json.dumps({"error": "Skipped: at most 5 tool calls per step."})
                else:
                    label = describe(name, args)[:200]
                    trace(job, "\n→ " + label, text="", phase=label + " …")
                    result = run_tool(name, args, proposals)
                    failed = result.startswith('{"error"')
                    trace(job, "\n  " + ("✗ " if failed else "✓ ") + result[:300] + ("…" if len(result) > 300 else "") + "\n")
                    used.append(label + (" ✗" if failed else ""))
                messages.append({"role": "tool", "tool_name": name, "content": result})
            publish(job, phase="Ollama wertet aus …")
        raise Limit("Zu viele Werkzeugschritte. Bitte die Frage eingrenzen.")
    except Cancelled as exc:
        if usable_answer(exc.partial) and not used:
            return {"answer": exc.partial, "stopped": True, "tokens": totals}
        error = Limit("Antwort gestoppt." + (" Ausgeführte Werkzeuge siehe unten." if used else ""))
        error.tools, error.proposals = used, proposals
        raise error from None
    except Exception as exc:
        exc.tools, exc.proposals = used, proposals
        raise


TEST_TOOL = [{"type": "function", "function": {
    "name": "get_temperature", "description": "Returns the current temperature of a room.",
    "parameters": {"type": "object", "properties": {"room": {"type": "string"}}, "required": ["room"]}}}]


def ollama_version():
    conn = http.client.HTTPConnection(OPTIONS["ollama_host"], OPTIONS["ollama_port"], timeout=5)
    try:
        conn.request("GET", "/api/version")
        res = conn.getresponse()
        if res.status != 200:
            raise Limit("HTTP " + str(res.status))
        return str(json.loads(bounded(res, 4096)).get("version"))[:40]
    finally:
        conn.close()


def test_model(model):
    """Check server, model, answer, tool calling and Home Assistant; stops after the first Ollama failure."""
    rows = []
    address = "{}:{}".format(OPTIONS["ollama_host"], OPTIONS["ollama_port"])

    def ask(text, tools=None):
        return ollama_pass({"sequence": 0}, model, [{"role": "user", "content": text}],
                           time.monotonic() + OPTIONS["timeout"], ("test", model), tools)

    def server():
        return address + " · Version " + ollama_version()

    def installed():
        with MODEL_LOCK:
            CACHE["catalog_expiry"] = 0
        if model not in catalog()["models"]:
            raise Limit("„" + model + "“ ist auf dem Server nicht vorhanden." if model else "Kein Modell ausgewählt.")
        return model

    def answer():
        start = time.monotonic()
        text, metrics, _, _ = ask("Antworte nur mit dem Wort OK.")
        if not usable_answer(text):
            raise Limit("Das Modell hat keinen Text geliefert.")
        speed = metrics["eval_count"] / (metrics["eval_duration"] / 1e9) if metrics["eval_duration"] else 0
        return f"{time.monotonic() - start:.1f} s" + (f" · {speed:.0f} Tokens/s" if speed else "")

    def tools():
        calls = ask("Wie warm ist es im Wohnzimmer? Nutze das Werkzeug get_temperature.", TEST_TOOL)[3]
        if not any((call.get("function") or {}).get("name") == "get_temperature" for call in calls):
            raise Limit("Das Modell hat das Werkzeug nicht aufgerufen. Für „Ollama + HA-Werkzeuge“ ungeeignet.")
        return "funktioniert"

    def home_assistant():
        return "Version " + str(api("config", maximum=262144).get("version"))

    def step(label, check):
        try:
            row = {"ok": True, "label": label, "detail": check()}
        except Limit as exc:
            row = {"ok": False, "label": label, "detail": str(exc)}
        except Exception as exc:
            timeout = isinstance(exc, TimeoutError) or "timed out" in str(exc)
            row = {"ok": False, "label": label, "detail": "Zeitlimit überschritten" if timeout else "nicht erreichbar"}
        rows.append(row)
        return row["ok"]

    if step("Ollama-Server", server) and step("Modell", installed) and step("Antwort", answer):
        step("Tool-Calling", tools)
    step("Home-Assistant-API", home_assistant)
    return rows


def configured_test():
    """Model test switched on in the app configuration; the result goes to the log and to HA notifications."""
    model = str(OPTIONS.get("test_model") or "").strip()
    print("Modelltest läuft:", model, flush=True)
    rows = test_model(model)
    lines = [("✅ " if row["ok"] else "❌ ") + row["label"] + ": " + row["detail"] for row in rows]
    passed = all(row["ok"] for row in rows)
    print("\n".join(["Modelltest " + ("BESTANDEN" if passed else "FEHLGESCHLAGEN") + ": " + model, *lines]), flush=True)
    try:
        api("services/persistent_notification/create", {
            "notification_id": "chatha_model_test", "message": "\n\n".join(lines),
            "title": "ChatHA-Modelltest " + ("bestanden" if passed else "fehlgeschlagen") + ": " + model})
    except (OSError, ValueError, Limit, http.client.HTTPException) as exc:
        print("Could not create notification:", type(exc).__name__)


def startup_check():
    """One line in the app log after every start, so a wrong address is visible immediately."""
    address = "{}:{}".format(OPTIONS["ollama_host"], OPTIONS["ollama_port"])
    found = catalog()
    if found["connected"]:
        print("Ollama OK:", address, "-", len(found["models"]), "models:", ", ".join(found["models"][:20]) or "none")
    else:
        print("Ollama NOT reachable:", address, "- check ollama_host, ollama_port and that Ollama listens on 0.0.0.0")
    if OPTIONS.get("model_test") is True:
        configured_test()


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
    return OPTIONS.get("ha_mcp_agent") or "conversation.qwen4_35b_a3b_2"


def kept(exc):
    """Tool calls and proposals made before a request failed."""
    return {name: getattr(exc, name) for name in ("tools", "proposals") if getattr(exc, name, None)}


def respond(uid, key, turn_id, model, messages, mode, job):
    try:
        if mode == "ha":
            outcome = ha_agent_response(model, messages)
        elif mode == "tools":
            outcome = tools_response(job, model, messages, (uid, key))
        else:
            outcome = direct_response(job, model, messages, (uid, key))
    except Limit as exc:
        outcome = {"error": str(exc), **kept(exc)}
    except Exception as exc:
        print("Chat request failed:", type(exc).__name__)
        outcome = {"error": "Antwort unterbrochen oder Zeitlimit erreicht.", **kept(exc)}
    with LOCK:
        try:
            chats = load(uid)
            turn = chats[key]["turns"][-1]
            if turn.get("id") == turn_id:
                turn.pop("error", None)
                turn.update(outcome)
                try:
                    write(DATA / (uid + ".json"), chats)
                except (Limit, OSError) as exc:
                    print("Could not save answer:", type(exc).__name__)
        finally:
            PENDING.discard((uid, key))
            JOBS.pop((uid, key), None)


def request(uid, msg):
    key, op = msg.get("chat", ""), msg["op"]
    text = msg.get("text", "").strip()
    if not isinstance(key, str) or op not in ("list", "send", "rename", "delete", "cancel", "apply", "restore"):
        raise ValueError()
    if op == "cancel":
        with LOCK:
            job = JOBS.get((uid, key))
            if not job or job.get("mode") not in ("ollama", "tools"):
                raise Limit("Nur laufende Ollama-Antworten lassen sich stoppen.")
            job["cancel"] = True
            publish(job, phase="Wird gestoppt …")
            conn = CONNS.get((uid, key))
            sock = conn.sock if conn else None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return {"cancelled": True}
    if op in ("apply", "restore"):
        decide(uid, key, op, msg.get("proposal"))
        op, msg = "list", {}
    if op in ("send", "rename") and not 0 < len(text) <= 24000:
        raise ValueError()
    if op == "send":
        mode = msg.get("mode", "ha")
        if mode == "ha":
            model = ha_agent()
        elif mode in ("ollama", "tools"):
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
                if mode != "ha":
                    chat["model"] = model
                token = uuid4().hex
                chat["updated"] = datetime.now(timezone.utc).isoformat()
                chat["turns"].append(dict(id=token, question=text, model=model, mode=mode,
                    error="Antwort unterbrochen. Ausführung vor erneutem Senden prüfen."))
            if time.monotonic()-LAST.get("write", -10) < 0.5:
                raise Limit("Bitte kurz warten.")
            write(DATA / (uid + ".json"), chats, (len(PENDING)+int(op=="send"))*(MAX_REPLY+MAX_PROPOSAL_BYTES+16384))
            LAST["write"] = time.monotonic()
            if op == "send":
                LAST["send"] = time.monotonic()
                PENDING.add((uid, key))
                job = {"sequence": 1, "text": "", "mode": mode,
                       "phase": {"ha": "HA-Agent arbeitet …"}.get(mode, "Modell wird geladen und liest die Anfrage …")}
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

    def progress(self, uid, key, seen):
        """Short polling instead of a stream: proxies such as HA ingress may buffer streams."""
        with LOCK:
            job = JOBS.get((uid, key))
            data = {"done": True} if job is None else dict(job)
        if data.get("sequence") == seen:
            data = {"sequence": seen}
        self.send(data)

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
        elif re.fullmatch(r"/progress/[a-f0-9]{32}/[0-9]{1,9}", path):
            _, _, key, seen = path.split("/")
            self.progress(uid, key, int(seen))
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
    threading.Thread(target=startup_check, daemon=True).start()
    print("ChatHA ready on ingress port 8099")
    Server(("0.0.0.0", 8099), Handler).serve_forever()
