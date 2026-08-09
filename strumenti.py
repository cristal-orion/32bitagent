#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
strumenti.py - Tool dell'agente: file, ricerca, sistema, lavori in background.

Solo libreria standard (niente pip), pensato per macchine deboli/32-bit.

Espone:
    DECLARATIONS   lista di functionDeclarations in formato Gemini
    IMPL           dict nome -> funzione(args, confirm) -> dict
    get_workdir / set_workdir / resolve    cartella di lavoro condivisa
    set_auto_safe / is_safe_command        allowlist comandi in sola lettura

Convenzioni:
- ogni tool ritorna un dict JSON-serializzabile;
- 'confirm(descrizione) -> bool' chiede conferma all'utente (la GUI la mostra
  come barra da tastiera). I tool in sola lettura non chiedono nulla;
- la chiave speciale "_image" ({"mimeType","data" base64}) viene estratta da
  chi chiama e mostrata al modello come immagine (usata da screenshot).
"""

import os
import re
import sys
import time
import signal
import base64
import shutil
import shlex
import fnmatch
import platform
import subprocess

MAX_OUTPUT_CHARS = 20000
MAX_GREP_FILE_BYTES = 2 * 1024 * 1024      # oltre questa taglia il file si salta
JOBS_DIR = os.path.expanduser("~/.cache/agente/jobs")

# cartelle da ignorare in ricerche/tree
SKIP_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".cache", "dist", "build", ".tox",
}


# ----------------------------------------------------------------------------
# Cartella di lavoro
# ----------------------------------------------------------------------------

_WORKDIR = [os.getcwd()]


def get_workdir():
    return _WORKDIR[0]


def set_workdir(path):
    """Imposta la cartella di lavoro. Ritorna il percorso assoluto."""
    p = os.path.abspath(os.path.expanduser(path or "~"))
    if not os.path.isdir(p):
        raise ValueError("non e' una cartella: " + p)
    _WORKDIR[0] = p
    return p


def resolve(path):
    """Percorso assoluto: espande ~ e risolve i relativi sulla cartella di lavoro."""
    if not path:
        return get_workdir()
    p = os.path.expanduser(path)
    if not os.path.isabs(p):
        p = os.path.join(get_workdir(), p)
    return os.path.normpath(p)


def relative(path):
    """Percorso mostrato all'agente: relativo alla workdir se ci sta dentro."""
    try:
        rel = os.path.relpath(path, get_workdir())
        return path if rel.startswith("..") else rel
    except Exception:
        return path


def truncate(text, limit=MAX_OUTPUT_CHARS):
    if text is None:
        return ""
    if len(text) > limit:
        return text[:limit] + "\n...[output troncato]"
    return text


def _human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.0f %s" % (n, unit) if unit == "B" else "%.1f %s" % (n, unit)
        n /= 1024.0


def _read_text(path, default=""):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read()
    except Exception:
        return default


def _run(cmd, timeout=20, cwd=None, stdin_data=None):
    """subprocess.run senza shell, tollerante agli errori.
    stdin e' /dev/null se non passiamo dati: cosi' un comando che legge da
    tastiera fallisce subito invece di restare appeso fino al timeout."""
    kw = {"capture_output": True, "text": True, "timeout": timeout,
          "cwd": cwd or get_workdir()}
    if stdin_data is None:
        kw["stdin"] = subprocess.DEVNULL
    else:
        kw["input"] = stdin_data
    try:
        return subprocess.run(cmd, **kw)
    except Exception:
        return None


# ----------------------------------------------------------------------------
# Allowlist: comandi in sola lettura che non richiedono conferma
# ----------------------------------------------------------------------------

_AUTO_SAFE = [True]


def set_auto_safe(value):
    _AUTO_SAFE[0] = bool(value)


def get_auto_safe():
    return _AUTO_SAFE[0]


# comandi che non modificano niente
SAFE_CMDS = {
    "ls", "cat", "head", "tail", "wc", "file", "stat", "du", "df", "pwd",
    "echo", "date", "uptime", "free", "uname", "hostname", "id", "whoami",
    "arch", "nproc", "lsb_release", "lscpu", "lsblk", "lsusb", "lspci",
    "lsmod", "grep", "egrep", "fgrep", "zgrep", "sort", "uniq", "cut", "tr",
    "nl", "rev", "column", "fold", "expand", "diff", "cmp", "comm",
    "basename", "dirname", "realpath", "readlink", "md5sum", "sha1sum",
    "sha256sum", "printf", "seq", "tree", "locale", "env", "printenv",
    "groups", "users", "who", "w", "last", "vmstat", "iostat", "pidof",
    "pgrep", "ps", "jobs", "type", "which", "whereis", "man", "info",
    "python3", "python", "pip3", "pip", "node", "gcc", "make",
    "git", "sed", "awk", "find", "dpkg", "apt", "apt-cache", "systemctl",
    "journalctl", "xrandr", "xdpyinfo", "ip", "ifconfig", "ss", "netstat",
    "mount", "lsof", "strings", "od", "xxd", "hexdump", "base64", "jq",
}

# sottocomandi git che leggono soltanto
SAFE_GIT = {
    "status", "diff", "log", "show", "branch", "remote", "ls-files", "blame",
    "describe", "rev-parse", "shortlog", "grep", "config", "tag", "stash",
    "cat-file", "reflog", "whatchanged", "count-objects", "ls-remote", "var",
    "check-ignore", "symbolic-ref", "merge-base", "name-rev", "version",
}

# per alcuni comandi solo certi sottocomandi/flag sono innocui
_SUB_ALLOW = {
    "dpkg": {"-l", "-s", "-L", "-p", "-S", "--list", "--status", "--listfiles",
             "--print-avail", "--search", "--get-selections"},
    "apt": {"list", "show", "policy", "search", "depends", "rdepends"},
    "systemctl": {"status", "is-active", "is-enabled", "is-failed", "show",
                  "list-units", "list-unit-files", "list-timers", "cat",
                  "get-default", "--version"},
    "python3": {"--version", "-V", "-VV"},
    "python": {"--version", "-V", "-VV"},
    "pip3": {"list", "show", "freeze", "--version"},
    "pip": {"list", "show", "freeze", "--version"},
    "node": {"--version", "-v"},
    "gcc": {"--version", "-v", "-dumpmachine"},
    "make": {"-n", "--dry-run", "--version", "-v"},
    "ip": {"a", "addr", "link", "route", "r", "neigh", "-c"},
    "xrandr": {"--query", "-q", "--current", "--listmonitors", "--verbose"},
    "mount": set(),          # solo 'mount' nudo
    "jobs": set(),
}

# flag che trasformano un comando "innocuo" in uno che scrive
_BAD_FLAGS = {
    "sed": ("-i", "--in-place"),
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint",
             "-fprint0", "-fprintf", "-fls"),
    "python3": (), "python": (),
}

# metacaratteri che permettono redirezioni/concatenazioni: fuori dall'allowlist
_UNSAFE_CHARS = (">", "<", "`", "$(", ";", "&", "\n", "\r", "${")


def is_safe_command(command):
    """True se 'command' e' una pipeline di soli comandi in sola lettura.

    Conservativo per scelta: al primo dubbio ritorna False e l'agente chiedera'
    conferma. Nessuna redirezione, nessun ';', '&&', backtick o $(...).
    """
    cmd = (command or "").strip()
    if not cmd or len(cmd) > 400:
        return False
    for ch in _UNSAFE_CHARS:
        if ch in cmd:
            return False
    for segment in cmd.split("|"):
        segment = segment.strip()
        if not segment:
            return False
        try:
            toks = shlex.split(segment)
        except ValueError:
            return False
        if not toks:
            return False
        prog = os.path.basename(toks[0])
        if prog not in SAFE_CMDS:
            return False
        rest = toks[1:]
        for bad in _BAD_FLAGS.get(prog, ()):
            if any(t == bad or t.startswith(bad + "=") for t in rest):
                return False
        if prog == "git":
            sub = next((t for t in rest if not t.startswith("-")), "")
            if sub not in SAFE_GIT:
                return False
            if sub == "config" and not any(t.startswith("--get") or t == "-l"
                                           or t == "--list" for t in rest):
                return False
            if sub == "stash" and "list" not in rest and "show" not in rest:
                return False
        elif prog in _SUB_ALLOW:
            allowed = _SUB_ALLOW[prog]
            if not allowed:
                if rest:
                    return False
            else:
                if not rest or rest[0] not in allowed:
                    return False
    return True


def _needs_confirm(command):
    return not (get_auto_safe() and is_safe_command(command))


# ----------------------------------------------------------------------------
# File: lettura, scrittura, modifica chirurgica
# ----------------------------------------------------------------------------

def tool_read_file(args, confirm):
    path = resolve(args.get("path", ""))
    start = args.get("start_line")
    end = args.get("end_line")
    try:
        with open(path, "r", errors="replace") as f:
            if start is None and end is None:
                return {"path": relative(path), "content": truncate(f.read())}
            lines = f.readlines()
    except Exception as e:
        return {"error": str(e)}
    total = len(lines)
    try:
        a = max(1, int(start or 1))
        b = min(total, int(end) if end else total)
    except Exception:
        return {"error": "start_line/end_line devono essere numeri"}
    if a > total:
        return {"error": "il file ha solo %d righe" % total}
    chunk = "".join("%d\t%s" % (i, lines[i - 1]) for i in range(a, b + 1))
    return {"path": relative(path), "lines": "%d-%d di %d" % (a, b, total),
            "content": truncate(chunk)}


def tool_write_file(args, confirm):
    path = resolve(args.get("path", ""))
    content = args.get("content", "")
    esiste = os.path.exists(path)
    if not confirm("%s il file:\n%s\n(%d caratteri)" % (
            "Sovrascrivere" if esiste else "Creare", relative(path), len(content))):
        return {"error": "Scrittura annullata dall'utente."}
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return {"result": "Scritti %d caratteri in %s" % (len(content), relative(path))}
    except Exception as e:
        return {"error": str(e)}


def _snippet(text, limit=240):
    t = text if len(text) <= limit else text[:limit] + " ...[taglio]"
    return t.replace("\n", "\\n")


def tool_edit_file(args, confirm):
    """Sostituzione esatta di un pezzo di testo: non riscrive tutto il file."""
    path = resolve(args.get("path", ""))
    old = args.get("old_text")
    new = args.get("new_text")
    if old is None or new is None:
        return {"error": "servono old_text e new_text"}
    if not os.path.isfile(path):
        return {"error": "file non trovato: " + relative(path)}
    try:
        with open(path, "r", errors="replace") as f:
            text = f.read()
    except Exception as e:
        return {"error": str(e)}
    if old == new:
        return {"error": "old_text e new_text sono identici"}
    n = text.count(old)
    if n == 0:
        return {"error": "old_text non trovato in %s: copia il testo esatto dal "
                         "file (spazi e indentazione compresi)" % relative(path)}
    tutte = bool(args.get("all"))
    if n > 1 and not tutte:
        return {"error": "old_text compare %d volte: aggiungi righe di contesto "
                         "per renderlo unico, oppure passa all=true" % n}
    if not confirm("Modificare %s (%d sostituzione%s):\n- %s\n+ %s" % (
            relative(path), n, "" if n == 1 else "i",
            _snippet(old), _snippet(new))):
        return {"error": "Modifica annullata dall'utente."}
    try:
        nuovo = text.replace(old, new) if tutte else text.replace(old, new, 1)
        with open(path, "w") as f:
            f.write(nuovo)
    except Exception as e:
        return {"error": str(e)}
    riga = text[:text.index(old)].count("\n") + 1
    return {"result": "%s: %d sostituzione%s (prima a riga %d), %+d caratteri" % (
        relative(path), n if tutte else 1, "" if n == 1 else "i", riga,
        len(nuovo) - len(text))}


def tool_list_dir(args, confirm):
    path = resolve(args.get("path") or ".")
    try:
        out = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            if os.path.isdir(full):
                out.append(name + "/")
            else:
                try:
                    out.append("%s  (%s)" % (name, _human(os.path.getsize(full))))
                except Exception:
                    out.append(name)
        return {"path": relative(path), "entries": out}
    except Exception as e:
        return {"error": str(e)}


# ----------------------------------------------------------------------------
# Ricerca
# ----------------------------------------------------------------------------

def _is_binary(path):
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(2048)
    except Exception:
        return True


def _walk_files(root, name_glob="*", include_dirs=False, limit=20000):
    """Cammina in root saltando le cartelle rumorose. Genera percorsi assoluti."""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames)
                       if d not in SKIP_DIRS and not d.startswith(".git")]
        if include_dirs:
            for d in dirnames:
                if fnmatch.fnmatch(d, name_glob):
                    yield os.path.join(dirpath, d)
        for name in sorted(filenames):
            if fnmatch.fnmatch(name, name_glob):
                yield os.path.join(dirpath, name)
                n += 1
                if n >= limit:
                    return


def tool_search_text(args, confirm):
    """grep ricorsivo in Python: cerca un pattern nei file di testo."""
    pattern = args.get("pattern") or ""
    if not pattern:
        return {"error": "pattern vuoto"}
    root = resolve(args.get("path") or ".")
    name_glob = args.get("glob") or "*"
    limite = min(int(args.get("max_results") or 60), 400)
    flags = 0 if args.get("case_sensitive") else re.IGNORECASE
    if args.get("regex") is False:
        pattern = re.escape(pattern)
    try:
        rx = re.compile(pattern, flags)
    except re.error as e:
        return {"error": "regex non valida (%s); usa regex=false per cercare "
                         "il testo letterale" % e}
    if not os.path.exists(root):
        return {"error": "percorso non trovato: " + relative(root)}
    if os.path.isfile(root):
        files = [root]
    else:
        files = _walk_files(root, name_glob)
    hits, scanned, troncato = [], 0, False
    for path in files:
        try:
            if os.path.getsize(path) > MAX_GREP_FILE_BYTES or _is_binary(path):
                continue
        except Exception:
            continue
        scanned += 1
        try:
            with open(path, "r", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if rx.search(line):
                        testo = line.strip()
                        hits.append("%s:%d: %s" % (
                            relative(path), i,
                            testo if len(testo) <= 200 else testo[:200] + "..."))
                        if len(hits) >= limite:
                            troncato = True
                            break
        except Exception:
            continue
        if troncato:
            break
    return {"matches": hits, "count": len(hits), "files_scanned": scanned,
            "truncated": troncato}


def tool_find_files(args, confirm):
    """Cerca file/cartelle per nome (glob tipo '*.py', 'kdeglobals*')."""
    pattern = args.get("pattern") or "*"
    root = resolve(args.get("path") or ".")
    limite = min(int(args.get("max_results") or 200), 1000)
    if not os.path.isdir(root):
        return {"error": "non e' una cartella: " + relative(root)}
    out = []
    for p in _walk_files(root, pattern, include_dirs=True):
        out.append(relative(p) + ("/" if os.path.isdir(p) else ""))
        if len(out) >= limite:
            break
    return {"path": relative(root), "found": out, "count": len(out),
            "truncated": len(out) >= limite}


def tool_tree(args, confirm):
    """Albero della cartella, profondita' limitata."""
    root = resolve(args.get("path") or ".")
    depth = max(1, min(int(args.get("depth") or 2), 6))
    max_entries = min(int(args.get("max_entries") or 300), 1000)
    if not os.path.isdir(root):
        return {"error": "non e' una cartella: " + relative(root)}
    righe, contati = [], [0]

    def cammina(d, prefisso, livello):
        if livello > depth or contati[0] >= max_entries:
            return
        try:
            voci = sorted(os.listdir(d))
        except Exception as e:
            righe.append(prefisso + "[" + str(e) + "]")
            return
        voci = [v for v in voci if v not in SKIP_DIRS]
        for i, nome in enumerate(voci):
            if contati[0] >= max_entries:
                righe.append(prefisso + "...[troncato]")
                return
            full = os.path.join(d, nome)
            ultimo = (i == len(voci) - 1)
            ramo = "`-- " if ultimo else "|-- "
            is_dir = os.path.isdir(full)
            righe.append(prefisso + ramo + nome + ("/" if is_dir else ""))
            contati[0] += 1
            if is_dir:
                cammina(full, prefisso + ("    " if ultimo else "|   "), livello + 1)

    righe.append(relative(root) + "/")
    cammina(root, "", 1)
    return {"tree": truncate("\n".join(righe)), "entries": contati[0]}


# ----------------------------------------------------------------------------
# Comandi, lavori in background, processi
# ----------------------------------------------------------------------------

_JOBS = {}          # id -> dict
_JOB_SEQ = [0]


def _new_job_id():
    _JOB_SEQ[0] += 1
    return "j%d" % _JOB_SEQ[0]


def _start_job(cmd, cwd, shell=True, etichetta=None):
    """Avvia un comando in background scrivendo l'output su file di log."""
    os.makedirs(JOBS_DIR, exist_ok=True)
    jid = _new_job_id()
    logpath = os.path.join(JOBS_DIR, jid + ".log")
    log = open(logpath, "wb")
    try:
        proc = subprocess.Popen(cmd, shell=shell, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, cwd=cwd,
                                start_new_session=True)
    except Exception as e:
        log.close()
        raise e
    _JOBS[jid] = {"id": jid, "cmd": etichetta or (cmd if shell else " ".join(cmd)),
                  "proc": proc, "log": logpath, "started": time.time(),
                  "cwd": cwd, "logfile": log}
    return _JOBS[jid]


def _tail(path, n=40):
    try:
        with open(path, "r", errors="replace") as f:
            righe = f.readlines()
    except Exception:
        return ""
    return "".join(righe[-n:])


def _job_state(job):
    rc = job["proc"].poll()
    if rc is None:
        return "in corso", None
    log = job.pop("logfile", None)     # a job concluso chiudo il file di log
    if log is not None:
        try:
            log.close()
        except Exception:
            pass
    return ("finito" if rc == 0 else "errore"), rc


def tool_run_bash(args, confirm):
    command = args.get("command", "")
    if not command.strip():
        return {"error": "comando vuoto"}
    cwd = resolve(args.get("cwd")) if args.get("cwd") else get_workdir()
    if not os.path.isdir(cwd):
        return {"error": "cwd inesistente: " + str(args.get("cwd"))}
    background = bool(args.get("background"))
    try:
        timeout = max(1, min(int(args.get("timeout") or 120), 900))
    except Exception:
        timeout = 120

    if background:
        if not confirm("Avviare in background:\n%s\n(cartella: %s)" % (command, cwd)):
            return {"error": "Comando annullato dall'utente."}
        try:
            job = _start_job(command, cwd)
        except Exception as e:
            return {"error": str(e)}
        return {"job_id": job["id"],
                "result": "avviato in background come %s; controlla con il tool "
                          "'job' (action=status)" % job["id"]}

    if _needs_confirm(command):
        if not confirm("Eseguire il comando:\n%s\n(cartella: %s)" % (command, cwd)):
            return {"error": "Comando annullato dall'utente."}
    try:
        p = subprocess.run(command, shell=True, capture_output=True, text=True,
                           timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)
        out = p.stdout or ""
        if p.stderr:
            out += "\n[stderr]\n" + p.stderr
        return {"exit_code": p.returncode, "output": truncate(out.strip())}
    except subprocess.TimeoutExpired:
        return {"error": "Timeout: superati i %d secondi. Per i comandi lunghi "
                         "usa background=true e poi il tool 'job'." % timeout}
    except Exception as e:
        return {"error": str(e)}


def tool_job(args, confirm):
    """Gestisce i comandi avviati in background: list/status/output/kill."""
    action = (args.get("action") or "list").lower()
    jid = args.get("job_id")

    if action == "list":
        elenco = []
        for j in _JOBS.values():
            stato, rc = _job_state(j)
            elenco.append({"job_id": j["id"], "cmd": j["cmd"], "stato": stato,
                           "exit_code": rc,
                           "durata_s": int(time.time() - j["started"])})
        return {"jobs": elenco, "count": len(elenco)}

    job = _JOBS.get(jid)
    if not job:
        return {"error": "job '%s' sconosciuto (usa action=list)" % jid}
    stato, rc = _job_state(job)

    if action == "status":
        return {"job_id": jid, "cmd": job["cmd"], "stato": stato, "exit_code": rc,
                "durata_s": int(time.time() - job["started"]),
                "ultime_righe": truncate(_tail(job["log"], 25), 4000)}
    if action == "output":
        try:
            n = max(1, min(int(args.get("lines") or 200), 2000))
        except Exception:
            n = 200
        return {"job_id": jid, "stato": stato, "exit_code": rc,
                "output": truncate(_tail(job["log"], n))}
    if action == "kill":
        if rc is not None:
            return {"result": "il job %s era gia' concluso (exit %s)" % (jid, rc)}
        if not confirm("Terminare il job %s?\n%s" % (jid, job["cmd"])):
            return {"error": "Annullato dall'utente."}
        try:
            os.killpg(os.getpgid(job["proc"].pid), signal.SIGTERM)
        except Exception:
            try:
                job["proc"].terminate()
            except Exception as e:
                return {"error": str(e)}
        return {"result": "segnale TERM inviato a " + jid}
    return {"error": "action non valida: usa list, status, output o kill"}


def tool_python_run(args, confirm):
    """Esegue un frammento di Python (calcoli, conversioni, elaborazioni)."""
    code = args.get("code") or ""
    if not code.strip():
        return {"error": "codice vuoto"}
    try:
        timeout = max(1, min(int(args.get("timeout") or 60), 300))
    except Exception:
        timeout = 60
    anteprima = code if len(code) <= 400 else code[:400] + "\n...[taglio]"
    if not confirm("Eseguire questo Python:\n" + anteprima):
        return {"error": "Esecuzione annullata dall'utente."}
    try:
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=timeout, cwd=get_workdir(),
                           stdin=subprocess.DEVNULL)
        out = p.stdout or ""
        if p.stderr:
            out += "\n[stderr]\n" + p.stderr
        return {"exit_code": p.returncode, "output": truncate(out.strip())}
    except subprocess.TimeoutExpired:
        return {"error": "Timeout: superati i %d secondi." % timeout}
    except Exception as e:
        return {"error": str(e)}


def tool_git(args, confirm):
    """Comandi git nella cartella di lavoro. I comandi di sola lettura non
    chiedono conferma; quelli che scrivono (commit, add, push...) si'."""
    raw = (args.get("args") or "").strip()
    if not raw:
        return {"error": "manca 'args' (es. 'status --short')"}
    try:
        toks = shlex.split(raw)
    except ValueError as e:
        return {"error": "argomenti non interpretabili: " + str(e)}
    if toks and toks[0] == "git":
        toks = toks[1:]
    if not toks:
        return {"error": "manca il sottocomando git"}
    sub = next((t for t in toks if not t.startswith("-")), "")
    sola_lettura = is_safe_command("git " + raw)
    if not (sola_lettura and get_auto_safe()):
        if not confirm("Eseguire:\ngit %s\n(cartella: %s)" % (raw, get_workdir())):
            return {"error": "Comando annullato dall'utente."}
    env = dict(os.environ, GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0")
    try:
        p = subprocess.run(["git"] + toks, capture_output=True, text=True,
                           timeout=120, cwd=get_workdir(), env=env,
                           stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return {"error": "git non installato (sudo apt install git)"}
    except subprocess.TimeoutExpired:
        return {"error": "Timeout: git ha superato i 120 secondi."}
    except Exception as e:
        return {"error": str(e)}
    out = p.stdout or ""
    if p.stderr:
        out += ("\n[stderr]\n" if out else "") + p.stderr
    return {"subcommand": sub, "exit_code": p.returncode,
            "output": truncate(out.strip())}


def _proc_list(filtro=""):
    """Elenco processi leggendo /proc (niente dipendenza da 'ps')."""
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        base = "/proc/" + pid
        cmdline = _read_text(base + "/cmdline").replace("\0", " ").strip()
        nome = ""
        rss = 0
        stato = "?"
        for riga in _read_text(base + "/status").splitlines():
            if riga.startswith("Name:"):
                nome = riga.split(":", 1)[1].strip()
            elif riga.startswith("VmRSS:"):
                try:
                    rss = int(riga.split()[1]) * 1024
                except Exception:
                    rss = 0
            elif riga.startswith("State:"):
                stato = riga.split(":", 1)[1].strip().split()[0]
        if not nome:
            continue
        testo = cmdline or ("[" + nome + "]")
        if filtro and filtro.lower() not in (nome + " " + testo).lower():
            continue
        out.append({"pid": int(pid), "nome": nome, "ram": rss, "stato": stato,
                    "cmd": testo[:120]})
    out.sort(key=lambda d: d["ram"], reverse=True)
    return out


def tool_process(args, confirm):
    """Elenca i processi (ordinati per RAM) o ne termina uno."""
    action = (args.get("action") or "list").lower()
    if action == "list":
        try:
            limite = max(1, min(int(args.get("max_results") or 20), 100))
        except Exception:
            limite = 20
        elenco = _proc_list(args.get("filter") or "")
        totale = len(elenco)
        righe = ["%6d  %8s  %s  %s" % (p["pid"], _human(p["ram"]), p["stato"],
                                       p["cmd"]) for p in elenco[:limite]]
        return {"header": "  PID       RAM  ST  COMANDO", "processes": righe,
                "shown": len(righe), "total": totale}
    if action == "kill":
        try:
            pid = int(args.get("pid"))
        except Exception:
            return {"error": "pid mancante o non numerico"}
        nome = _read_text("/proc/%d/comm" % pid).strip()
        if not nome:
            return {"error": "processo %d non trovato" % pid}
        forza = bool(args.get("force"))
        sig = signal.SIGKILL if forza else signal.SIGTERM
        if not confirm("Terminare il processo %d (%s) con %s?" % (
                pid, nome, "KILL" if forza else "TERM")):
            return {"error": "Annullato dall'utente."}
        try:
            os.kill(pid, sig)
        except Exception as e:
            return {"error": str(e)}
        return {"result": "segnale %s inviato a %d (%s)" % (
            "KILL" if forza else "TERM", pid, nome)}
    return {"error": "action non valida: usa list o kill"}


# ----------------------------------------------------------------------------
# Sistema, desktop, schermo
# ----------------------------------------------------------------------------

def _os_release():
    for riga in _read_text("/etc/os-release").splitlines():
        if riga.startswith("PRETTY_NAME="):
            return riga.split("=", 1)[1].strip().strip('"')
    return platform.platform()


def _cpu_info():
    modello, n = "?", 0
    for riga in _read_text("/proc/cpuinfo").splitlines():
        if riga.startswith("model name") and modello == "?":
            modello = riga.split(":", 1)[1].strip()
        elif riga.startswith("processor"):
            n += 1
    if modello == "?":
        modello = platform.processor() or "?"
    return "%s (%d core logici)" % (modello, n or 1)


def _mem_info():
    vals = {}
    for riga in _read_text("/proc/meminfo").splitlines():
        parti = riga.split()
        if len(parti) >= 2 and parti[0].endswith(":"):
            try:
                vals[parti[0][:-1]] = int(parti[1]) * 1024
            except Exception:
                pass
    tot = vals.get("MemTotal", 0)
    disp = vals.get("MemAvailable", vals.get("MemFree", 0))
    swap_t = vals.get("SwapTotal", 0)
    swap_l = swap_t - vals.get("SwapFree", 0)
    ram = "%s totali, %s disponibili" % (_human(tot), _human(disp))
    if tot:
        ram += " (%d%% in uso)" % int(100 - (disp * 100.0 / tot))
    swap = ("%s usati su %s" % (_human(swap_l), _human(swap_t))) if swap_t else "assente"
    return ram, swap


def _battery():
    base = "/sys/class/power_supply"
    if not os.path.isdir(base):
        return None
    for nome in sorted(os.listdir(base)):
        if not nome.upper().startswith("BAT"):
            continue
        cap = _read_text(os.path.join(base, nome, "capacity")).strip()
        st = _read_text(os.path.join(base, nome, "status")).strip()
        if cap:
            return "%s%% (%s)" % (cap, st or "?")
    return None


def _temperature():
    letture = []
    base = "/sys/class/thermal"
    if os.path.isdir(base):
        for nome in sorted(os.listdir(base)):
            if not nome.startswith("thermal_zone"):
                continue
            raw = _read_text(os.path.join(base, nome, "temp")).strip()
            tipo = _read_text(os.path.join(base, nome, "type")).strip() or nome
            try:
                letture.append("%s %.0f C" % (tipo, int(raw) / 1000.0))
            except Exception:
                pass
    return ", ".join(letture) if letture else None


def _screen_size():
    if shutil.which("xrandr"):
        p = _run(["xrandr", "--current"], timeout=8)
        if p and p.returncode == 0:
            for riga in p.stdout.splitlines():
                if "*" in riga:
                    return riga.split()[0]
            for riga in p.stdout.splitlines():
                m = re.search(r"connected(?: primary)? (\d+x\d+)", riga)
                if m:
                    return m.group(1)
    if shutil.which("xdpyinfo"):
        p = _run(["xdpyinfo"], timeout=8)
        if p and p.returncode == 0:
            m = re.search(r"dimensions:\s+(\d+x\d+)", p.stdout)
            if m:
                return m.group(1)
    return None


SCREENSHOT_TOOLS = ("scrot", "import", "maim", "gnome-screenshot",
                    "xfce4-screenshooter", "spectacle", "grim", "xwd")
OPT_TOOLS = ("xclip", "wl-copy", "notify-send", "xdg-open", "pkexec", "git",
             "convert", "python3")


def has_screenshot_tool():
    """True se c'e' almeno un programma per catturare lo schermo."""
    return any(shutil.which(t) for t in SCREENSHOT_TOOLS)


def env_summary():
    """Riga sintetica su macchina e RAM, da mettere nel system prompt (leggera:
    legge solo /proc e /etc/os-release, niente sottoprocessi)."""
    ram, _ = _mem_info()
    return "%s | %s (%d bit) | RAM %s" % (
        _os_release(), platform.machine(),
        64 if sys.maxsize > 2**32 else 32, ram)


def tool_system_info(args, confirm):
    ram, swap = _mem_info()
    info = {
        "sistema": _os_release(),
        "kernel": "%s %s" % (platform.system(), platform.release()),
        "architettura": platform.machine() + " (%d bit)" % (64 if sys.maxsize > 2**32 else 32),
        "python": platform.python_version(),
        "cpu": _cpu_info(),
        "ram": ram,
        "swap": swap,
        "cartella_lavoro": get_workdir(),
    }
    try:
        u = shutil.disk_usage(get_workdir())
        info["disco_workdir"] = "%s liberi su %s" % (_human(u.free), _human(u.total))
    except Exception:
        pass
    try:
        u = shutil.disk_usage("/")
        info["disco_root"] = "%s liberi su %s" % (_human(u.free), _human(u.total))
    except Exception:
        pass
    try:
        up = float(_read_text("/proc/uptime").split()[0])
        info["accensione_da"] = "%d h %d min" % (up // 3600, (up % 3600) // 60)
    except Exception:
        pass
    try:
        l1, l5, l15 = os.getloadavg()
        info["carico_medio"] = "%.2f / %.2f / %.2f (1/5/15 min)" % (l1, l5, l15)
    except Exception:
        pass
    bat = _battery()
    if bat:
        info["batteria"] = bat
    temp = _temperature()
    if temp:
        info["temperature"] = temp
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or
               os.environ.get("DESKTOP_SESSION") or "?")
    info["desktop"] = "%s (%s)" % (desktop, "Wayland" if os.environ.get("WAYLAND_DISPLAY") else "X11")
    schermo = _screen_size()
    if schermo:
        info["schermo"] = schermo
    presenti = [t for t in SCREENSHOT_TOOLS + OPT_TOOLS if shutil.which(t)]
    info["programmi_utili_presenti"] = ", ".join(presenti) or "nessuno"
    return info


def _png_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        try:
            w = int.from_bytes(data[16:20], "big")
            h = int.from_bytes(data[20:24], "big")
            return w, h
        except Exception:
            return None
    return None


def _capture_screen(tmp_png, delay):
    """Prova gli strumenti di cattura disponibili. Ritorna il nome dell'usato."""
    if delay:
        time.sleep(min(delay, 20))
    tentativi = []
    if os.environ.get("WAYLAND_DISPLAY"):
        tentativi.append(("grim", ["grim", tmp_png]))
    tentativi += [
        ("scrot", ["scrot", "-o", tmp_png]),
        ("import", ["import", "-window", "root", tmp_png]),
        ("maim", ["maim", "-u", tmp_png]),
        ("xfce4-screenshooter", ["xfce4-screenshooter", "-f", "-s", tmp_png]),
        ("gnome-screenshot", ["gnome-screenshot", "-f", tmp_png]),
        ("spectacle", ["spectacle", "-b", "-n", "-o", tmp_png]),
    ]
    for nome, cmd in tentativi:
        if not shutil.which(cmd[0]):
            continue
        p = _run(cmd, timeout=40)
        if p is not None and p.returncode == 0 and os.path.exists(tmp_png) \
                and os.path.getsize(tmp_png) > 0:
            return nome
        try:
            os.remove(tmp_png)
        except Exception:
            pass
    # ultima spiaggia: xwd + convert
    if shutil.which("xwd") and shutil.which("convert"):
        xwd = tmp_png + ".xwd"
        p = _run(["xwd", "-root", "-silent", "-out", xwd], timeout=40)
        if p is not None and p.returncode == 0:
            p2 = _run(["convert", xwd, tmp_png], timeout=40)
            try:
                os.remove(xwd)
            except Exception:
                pass
            if p2 is not None and p2.returncode == 0 and os.path.exists(tmp_png):
                return "xwd+convert"
    return None


def _shrink(src_png, larghezza_max=1200, qualita=68):
    """Riduce l'immagine a JPEG se ImageMagick c'e' (meno banda sul netbook)."""
    magick = shutil.which("convert") or shutil.which("magick")
    if not magick:
        return None
    dst = src_png + ".jpg"
    cmd = [magick]
    if magick.endswith("magick"):
        cmd.append("convert")
    cmd += [src_png, "-resize", "%dx>" % larghezza_max, "-quality", str(qualita), dst]
    p = _run(cmd, timeout=60)
    if p is not None and p.returncode == 0 and os.path.exists(dst) \
            and os.path.getsize(dst) > 0:
        return dst
    return None


def tool_screenshot(args, confirm):
    """Cattura lo schermo e la passa al modello come immagine."""
    try:
        delay = max(0, min(int(args.get("delay") or 0), 20))
    except Exception:
        delay = 0
    motivo = (args.get("reason") or "").strip()
    descr = "Catturare uno screenshot dello schermo e inviarlo al modello?"
    if motivo:
        descr += "\nMotivo: " + motivo
    if delay:
        descr += "\n(dopo %d secondi di attesa)" % delay
    if not confirm(descr):
        return {"error": "Screenshot annullato dall'utente."}
    os.makedirs(JOBS_DIR, exist_ok=True)
    tmp = os.path.join(JOBS_DIR, "screen-%d.png" % int(time.time()))
    usato = _capture_screen(tmp, delay)
    if not usato:
        return {"error": "nessuno strumento di cattura funzionante. Installane uno:\n"
                         "  sudo apt install scrot\n(oppure imagemagick per 'import')"}
    try:
        with open(tmp, "rb") as f:
            raw = f.read()
        dim = _png_size(raw)
        mime = "image/png"
        piccolo = _shrink(tmp)
        if piccolo:
            with open(piccolo, "rb") as f:
                raw2 = f.read()
            if len(raw2) < len(raw):
                raw, mime = raw2, "image/jpeg"
            try:
                os.remove(piccolo)
            except Exception:
                pass
    except Exception as e:
        return {"error": str(e)}
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return {
        "result": "screenshot catturato con %s%s, %s" % (
            usato, (" (%dx%d)" % dim) if dim else "", _human(len(raw))),
        "_image": {"mimeType": mime,
                   "data": base64.b64encode(raw).decode("ascii")},
    }


def tool_open_path(args, confirm):
    """Apre un file, una cartella o un URL con l'applicazione predefinita."""
    target = (args.get("target") or "").strip()
    if not target:
        return {"error": "target vuoto"}
    e_url = bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", target))
    if not e_url:
        target = resolve(target)
        if not os.path.exists(target):
            return {"error": "non esiste: " + relative(target)}
    if not confirm("Aprire con l'applicazione predefinita:\n" + target):
        return {"error": "Annullato dall'utente."}
    for prog in ("xdg-open", "gio", "kfmclient", "kioclient"):
        exe = shutil.which(prog)
        if not exe:
            continue
        if prog == "gio":
            cmd = [exe, "open", target]
        elif prog in ("kfmclient", "kioclient"):
            cmd = [exe, "exec", target]
        else:
            cmd = [exe, target]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return {"result": "aperto con %s: %s" % (prog, target)}
        except Exception:
            continue
    return {"error": "nessun apri-file trovato (serve xdg-utils: "
                     "sudo apt install xdg-utils)"}


def tool_clipboard(args, confirm):
    """Legge o scrive gli appunti di sistema (xclip / wl-clipboard)."""
    action = (args.get("action") or "read").lower()
    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    if action == "read":
        if not confirm("Leggere il testo negli appunti e inviarlo al modello?"):
            return {"error": "Annullato dall'utente."}
        cmds = ([["wl-paste", "--no-newline"]] if wayland else []) + \
               [["xclip", "-selection", "clipboard", "-o"]]
        for cmd in cmds:
            if not shutil.which(cmd[0]):
                continue
            p = _run(cmd, timeout=10)
            if p is not None and p.returncode == 0:
                return {"text": truncate(p.stdout)}
        return {"error": "appunti non leggibili (sudo apt install xclip)"}
    if action == "write":
        testo = args.get("text")
        if testo is None:
            return {"error": "manca 'text'"}
        if not confirm("Copiare negli appunti %d caratteri?" % len(testo)):
            return {"error": "Annullato dall'utente."}
        cmds = ([["wl-copy"]] if wayland else []) + \
               [["xclip", "-selection", "clipboard"]]
        for cmd in cmds:
            if not shutil.which(cmd[0]):
                continue
            # xclip/wl-copy restano vivi a "possedere" la selezione: non li si
            # puo' attendere, altrimenti si blocca fino al timeout.
            try:
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                p.stdin.write(testo.encode("utf-8"))
                p.stdin.close()
            except Exception:
                continue
            time.sleep(0.25)
            if p.poll() in (None, 0):
                return {"result": "copiati %d caratteri negli appunti" % len(testo)}
        return {"error": "appunti non scrivibili (sudo apt install xclip)"}
    return {"error": "action non valida: usa read o write"}


def tool_notify(args, confirm):
    """Notifica sul desktop (utile a fine lavoro lungo)."""
    titolo = (args.get("title") or "agente").strip()
    messaggio = (args.get("message") or "").strip()
    if not messaggio:
        return {"error": "messaggio vuoto"}
    if not shutil.which("notify-send"):
        return {"error": "notify-send assente (sudo apt install libnotify-bin)"}
    urgenza = args.get("urgency") if args.get("urgency") in ("low", "normal", "critical") else "normal"
    p = _run(["notify-send", "-a", "agente", "-u", urgenza, titolo, messaggio], timeout=10)
    if p is None or p.returncode != 0:
        return {"error": "notifica non inviata"}
    return {"result": "notifica mostrata"}


_PKG_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]*$")


def tool_install_package(args, confirm):
    """Installa pacchetti Debian/Q4OS con apt (in background: sull'Atom e' lento)."""
    pkgs = args.get("packages")
    if isinstance(pkgs, str):
        pkgs = pkgs.split()
    if not pkgs:
        return {"error": "nessun pacchetto indicato"}
    cattivi = [p for p in pkgs if not _PKG_RX.match(p)]
    if cattivi:
        return {"error": "nomi di pacchetto non validi: " + ", ".join(cattivi)}
    if args.get("check_only"):
        stato = {}
        for p in pkgs:
            r = _run(["dpkg-query", "-W", "-f=${Status}", p], timeout=20)
            stato[p] = ("installato" if r and "install ok installed" in (r.stdout or "")
                        else "non installato")
        return {"stato": stato}
    if not shutil.which("apt-get"):
        return {"error": "apt-get non trovato: questo non e' un sistema Debian/Q4OS"}
    if not confirm("Installare con apt: %s ?\n(serve la password di root)" % " ".join(pkgs)):
        return {"error": "Installazione annullata dall'utente."}
    base = ["apt-get", "install", "-y", "--no-install-recommends"] + list(pkgs)
    if shutil.which("pkexec") and os.environ.get("DISPLAY"):
        cmd = ["pkexec"] + base
        come = "pkexec (chiedera' la password in una finestra)"
    elif shutil.which("sudo"):
        r = _run(["sudo", "-n", "true"], timeout=10)
        if r is None or r.returncode != 0:
            return {"error": "serve il permesso di root e non c'e' modo di chiederlo "
                             "senza terminale. Installa pkexec (policykit-1) oppure "
                             "esegui a mano:\n  sudo apt-get install " + " ".join(pkgs)}
        cmd = ["sudo", "-n"] + base
        come = "sudo senza password"
    else:
        return {"error": "ne' pkexec ne' sudo disponibili: installa a mano con\n"
                         "  su -c 'apt-get install %s'" % " ".join(pkgs)}
    try:
        job = _start_job(cmd, get_workdir(), shell=False,
                         etichetta="apt-get install " + " ".join(pkgs))
    except Exception as e:
        return {"error": str(e)}
    return {"job_id": job["id"],
            "result": "installazione avviata in background via %s; segui con il "
                      "tool 'job' (action=output, job_id=%s)" % (come, job["id"])}


def tool_change_dir(args, confirm):
    """Cambia la cartella di lavoro dell'agente."""
    path = args.get("path") or "~"
    try:
        nuovo = set_workdir(resolve(path))
    except Exception as e:
        return {"error": str(e)}
    try:
        voci = sorted(os.listdir(nuovo))[:40]
    except Exception:
        voci = []
    return {"result": "cartella di lavoro: " + nuovo, "workdir": nuovo,
            "contenuto": voci}


# ----------------------------------------------------------------------------
# Registro dei tool
# ----------------------------------------------------------------------------

IMPL = {
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "edit_file": tool_edit_file,
    "list_dir": tool_list_dir,
    "search_text": tool_search_text,
    "find_files": tool_find_files,
    "tree": tool_tree,
    "run_bash": tool_run_bash,
    "job": tool_job,
    "python_run": tool_python_run,
    "git": tool_git,
    "process": tool_process,
    "system_info": tool_system_info,
    "screenshot": tool_screenshot,
    "open_path": tool_open_path,
    "clipboard": tool_clipboard,
    "notify": tool_notify,
    "install_package": tool_install_package,
    "change_dir": tool_change_dir,
}


def _S(desc=None):
    d = {"type": "string"}
    if desc:
        d["description"] = desc
    return d


def _I(desc=None):
    d = {"type": "integer"}
    if desc:
        d["description"] = desc
    return d


def _B(desc=None):
    d = {"type": "boolean"}
    if desc:
        d["description"] = desc
    return d


DECLARATIONS = [
    {"name": "read_file",
     "description": "Legge un file di testo. Con start_line/end_line legge solo "
                    "quell'intervallo, numerando le righe: usalo per i file grandi.",
     "parameters": {"type": "object", "properties": {
         "path": _S("Percorso, anche relativo alla cartella di lavoro."),
         "start_line": _I("Prima riga (1 = inizio)."),
         "end_line": _I("Ultima riga.")}, "required": ["path"]}},

    {"name": "write_file",
     "description": "Crea o sovrascrive INTERAMENTE un file. Per cambiare poche "
                    "righe di un file esistente usa edit_file. Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "path": _S(), "content": _S()}, "required": ["path", "content"]}},

    {"name": "edit_file",
     "description": "Modifica chirurgica: sostituisce old_text con new_text in un "
                    "file esistente, senza riscrivere il resto. old_text deve "
                    "essere IDENTICO al file (spazi e indentazione compresi) e "
                    "unico: se compare piu' volte aggiungi righe di contesto "
                    "oppure passa all=true. Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "path": _S(),
         "old_text": _S("Testo esatto da sostituire."),
         "new_text": _S("Testo nuovo (stringa vuota per cancellare)."),
         "all": _B("Sostituisci tutte le occorrenze.")},
         "required": ["path", "old_text", "new_text"]}},

    {"name": "list_dir",
     "description": "Elenca il contenuto di una cartella con le dimensioni.",
     "parameters": {"type": "object", "properties": {"path": _S()}}},

    {"name": "search_text",
     "description": "Cerca un'espressione regolare dentro i file (grep ricorsivo). "
                    "Ritorna righe 'file:numero: testo'. Usalo per trovare dove "
                    "sta una funzione, una variabile o una stringa.",
     "parameters": {"type": "object", "properties": {
         "pattern": _S("Espressione regolare (o testo letterale con regex=false)."),
         "path": _S("Cartella o file di partenza (default: cartella di lavoro)."),
         "glob": _S("Filtro sui nomi, es. '*.py' o '*.kcsrc'."),
         "regex": _B("false = cerca il testo letterale. Default true."),
         "case_sensitive": _B("Default false (ignora maiuscole)."),
         "max_results": _I("Massimo righe da riportare (default 60).")},
         "required": ["pattern"]}},

    {"name": "find_files",
     "description": "Cerca file e cartelle per nome con un glob, ricorsivamente.",
     "parameters": {"type": "object", "properties": {
         "pattern": _S("Glob sul nome, es. '*.py', 'kdeglobals*'."),
         "path": _S("Cartella di partenza."),
         "max_results": _I()}, "required": ["pattern"]}},

    {"name": "tree",
     "description": "Mostra l'albero di una cartella (per capire com'e' fatto un "
                    "progetto). Salta .git, __pycache__, node_modules.",
     "parameters": {"type": "object", "properties": {
         "path": _S(), "depth": _I("Profondita', default 2, massimo 6."),
         "max_entries": _I()}}},

    {"name": "run_bash",
     "description": "Esegue un comando bash nella cartella di lavoro. I comandi di "
                    "sola lettura (ls, cat, grep, git status/diff/log, ps, df...) "
                    "partono subito; gli altri chiedono conferma. Per i comandi "
                    "lunghi (apt, compilazioni, download) usa background=true e poi "
                    "il tool 'job', invece di alzare il timeout.",
     "parameters": {"type": "object", "properties": {
         "command": _S("Il comando da eseguire."),
         "timeout": _I("Secondi prima di interrompere (default 120, max 900)."),
         "cwd": _S("Cartella in cui eseguirlo (default: cartella di lavoro)."),
         "background": _B("true = lancia e ritorna subito un job_id.")},
         "required": ["command"]}},

    {"name": "job",
     "description": "Gestisce i comandi lanciati in background: action=list elenca, "
                    "status da' stato e ultime righe, output legge il log, kill lo "
                    "termina.",
     "parameters": {"type": "object", "properties": {
         "action": _S("list | status | output | kill"),
         "job_id": _S("Id restituito da run_bash/install_package."),
         "lines": _I("Righe finali di log da leggere (action=output).")}}},

    {"name": "python_run",
     "description": "Esegue un frammento di Python e ne restituisce l'output: "
                    "comodo per calcoli, conversioni di colori, elaborazioni di "
                    "testo. Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "code": _S("Codice Python; stampa i risultati con print()."),
         "timeout": _I()}, "required": ["code"]}},

    {"name": "git",
     "description": "Esegue git nella cartella di lavoro. status/diff/log/show non "
                    "chiedono conferma; commit/add/push si'.",
     "parameters": {"type": "object", "properties": {
         "args": _S("Argomenti, es. 'status --short' o 'log --oneline -5'.")},
         "required": ["args"]}},

    {"name": "process",
     "description": "action=list elenca i processi ordinati per RAM occupata (utile "
                    "quando il PC rallenta), action=kill ne termina uno.",
     "parameters": {"type": "object", "properties": {
         "action": _S("list | kill"),
         "filter": _S("Mostra solo i processi che contengono questo testo."),
         "pid": _I("PID da terminare (action=kill)."),
         "force": _B("Usa KILL invece di TERM."),
         "max_results": _I()}}},

    # niente 'parameters': non prende argomenti (uno schema object vuoto puo'
    # far storcere il naso all'API)
    {"name": "system_info",
     "description": "Stato del computer: distribuzione, kernel, architettura, CPU, "
                    "RAM e swap, dischi, carico, batteria, temperature, desktop, "
                    "risoluzione dello schermo e programmi utili installati."},

    {"name": "screenshot",
     "description": "Cattura lo schermo e TE la mostra come immagine: usala per "
                    "verificare con i tuoi occhi il risultato di un tema, di una "
                    "finestra o di un errore a video. Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "delay": _I("Secondi di attesa prima di scattare (per aprire finestre)."),
         "reason": _S("Perche' ti serve: viene mostrato nella richiesta di conferma.")}}},

    {"name": "open_path",
     "description": "Apre un file, una cartella o un URL con l'applicazione "
                    "predefinita del desktop (xdg-open). Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "target": _S("Percorso o URL.")}, "required": ["target"]}},

    {"name": "clipboard",
     "description": "Appunti di sistema: action=read li legge, action=write ci "
                    "copia del testo. Chiede conferma.",
     "parameters": {"type": "object", "properties": {
         "action": _S("read | write"), "text": _S("Testo da copiare (write).")}}},

    {"name": "notify",
     "description": "Mostra una notifica sul desktop: usala per avvisare l'utente "
                    "quando un lavoro lungo in background e' finito.",
     "parameters": {"type": "object", "properties": {
         "title": _S(), "message": _S(),
         "urgency": _S("low | normal | critical")}, "required": ["message"]}},

    {"name": "install_package",
     "description": "Installa pacchetti di sistema con apt (Debian/Q4OS). Parte in "
                    "background: segui l'avanzamento col tool 'job'. Con "
                    "check_only=true controlla soltanto se sono gia' installati.",
     "parameters": {"type": "object", "properties": {
         "packages": _S("Nomi separati da spazio, es. 'scrot xclip'."),
         "check_only": _B("Solo verifica, non installa.")},
         "required": ["packages"]}},

    {"name": "change_dir",
     "description": "Cambia la cartella di lavoro: da quel momento i percorsi "
                    "relativi e i comandi partono da li'.",
     "parameters": {"type": "object", "properties": {
         "path": _S("Nuova cartella.")}, "required": ["path"]}},
]


# elenco leggibile per la finestra "Aiuto > Strumenti"
def describe():
    righe = []
    for d in DECLARATIONS:
        testo = re.sub(r"\s+", " ", d["description"])
        righe.append("%-16s %s" % (d["name"], testo[:110]))
    return "\n".join(righe)


if __name__ == "__main__":
    # diagnostica rapida: python3 strumenti.py
    print("cartella di lavoro:", get_workdir())
    for k, v in tool_system_info({}, lambda d: True).items():
        print("  %-26s %s" % (k, v))
    print("\ntool disponibili (%d):" % len(DECLARATIONS))
    print(describe())
    print("\nprova allowlist:")
    for c in ("ls -la", "git status", "cat a.txt | grep x", "rm -rf /",
              "echo ciao > f", "sed -i s/a/b/ f", "git commit -m x",
              "find . -name '*.py'", "find . -delete", "apt-get install foo"):
        print("  %-26s %s" % (c, "AUTO" if is_safe_command(c) else "conferma"))
