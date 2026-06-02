#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agente.py - Mini agente di coding da terminale per macchine deboli/32-bit.

- Solo libreria standard di Python (urllib, json, subprocess). Nessun pip.
- Parla con l'API Gemini di Google (generateContent + function calling).
- Tool: read_file, write_file, list_dir, run_bash (con conferma).

Uso:
    export GEMINI_API_KEY="la_tua_chiave"      # oppure ~/.config/agente/api_key
    python3 agente.py

Compatibile con Python 3.7+ (testato su 3.12). Footprint minimo: ideale per
Atom/2GB a 32 bit. Tutto il lavoro pesante e' sui server di Google.
"""

import os
import sys
import json
import ssl
import subprocess
import urllib.request
import urllib.error

# ----------------------------------------------------------------------------
# Configurazione
# ----------------------------------------------------------------------------

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
# Alternative valide: gemini-2.5-flash-lite (piu' economico),
# gemini-3.5-flash / gemini-2.5-pro (piu' capaci). Cambia con GEMINI_MODEL.

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
CONFIG_DIR = os.path.expanduser("~/.config/agente")
KEY_FILE = os.path.join(CONFIG_DIR, "api_key")

MAX_TOOL_TURNS = 50        # guardia anti-loop infinito di tool
MAX_OUTPUT_CHARS = 20000   # tronca output enormi (file/comandi) per non saturare

SYSTEM_PROMPT = (
    "Sei un assistente di coding che lavora da terminale su un computer Linux "
    "vecchio e poco potente. Sii conciso e diretto. Usa i tool a disposizione "
    "per leggere/scrivere file ed eseguire comandi quando serve, invece di "
    "limitarti a descrivere cosa fare. Rispondi in italiano. I percorsi sono "
    "relativi alla cartella di lavoro corrente salvo diversa indicazione."
)

# stato globale per le conferme: se l'utente sceglie "sempre", non chiede piu'
AUTO_APPROVE = False


# ----------------------------------------------------------------------------
# Chiave API
# ----------------------------------------------------------------------------

def load_api_key():
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        return key.strip()
    if os.path.isfile(KEY_FILE):
        with open(KEY_FILE, "r") as f:
            return f.read().strip()
    return None


def first_run_help():
    print("Nessuna chiave API trovata.\n")
    print("1) Crea una chiave su https://aistudio.google.com/apikey")
    print("   (puoi farlo dal telefono o da un altro PC, niente browser qui).")
    print("2) Poi una delle due:")
    print('     export GEMINI_API_KEY="la_tua_chiave"')
    print("   oppure salvala in un file:")
    print("     mkdir -p ~/.config/agente")
    print("     echo 'la_tua_chiave' > ~/.config/agente/api_key")
    print()


# ----------------------------------------------------------------------------
# Definizione dei tool (function declarations per Gemini)
# ----------------------------------------------------------------------------

TOOLS = [{
    "functionDeclarations": [
        {
            "name": "read_file",
            "description": "Legge e restituisce il contenuto di un file di testo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Percorso del file."}
                },
                "required": ["path"],
            },
        },
        {
            "name": "write_file",
            "description": "Scrive (sovrascrive) un file di testo con il contenuto dato. "
                           "Crea le cartelle mancanti. Richiede conferma utente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Percorso del file."},
                    "content": {"type": "string", "description": "Contenuto completo da scrivere."},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "list_dir",
            "description": "Elenca i file e le cartelle in un percorso (default: cartella corrente).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Percorso della cartella."}
                },
            },
        },
        {
            "name": "run_bash",
            "description": "Esegue un comando bash e restituisce stdout/stderr. "
                           "Richiede conferma utente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Il comando da eseguire."}
                },
                "required": ["command"],
            },
        },
    ]
}]


# ----------------------------------------------------------------------------
# Conferma per azioni che modificano/eseguono
# ----------------------------------------------------------------------------

def confirm(action_desc):
    global AUTO_APPROVE
    if AUTO_APPROVE:
        return True
    print("\n  -> Richiesta: " + action_desc)
    try:
        ans = input("     Eseguo? [s=si / n=no / a=si a tutto] ").strip().lower()
    except EOFError:
        return False
    if ans == "a":
        AUTO_APPROVE = True
        return True
    return ans in ("s", "si", "y", "yes")


# ----------------------------------------------------------------------------
# Implementazione dei tool
# ----------------------------------------------------------------------------

def truncate(text):
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + "\n...[output troncato]"
    return text


def tool_read_file(args):
    path = args.get("path", "")
    try:
        with open(path, "r", errors="replace") as f:
            return {"content": truncate(f.read())}
    except Exception as e:
        return {"error": str(e)}


def tool_write_file(args):
    path = args.get("path", "")
    content = args.get("content", "")
    if not confirm("scrivere il file '%s' (%d caratteri)" % (path, len(content))):
        return {"error": "Scrittura annullata dall'utente."}
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return {"result": "Scritto %d caratteri in %s" % (len(content), path)}
    except Exception as e:
        return {"error": str(e)}


def tool_list_dir(args):
    path = args.get("path") or "."
    try:
        entries = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            entries.append(name + ("/" if os.path.isdir(full) else ""))
        return {"entries": entries}
    except Exception as e:
        return {"error": str(e)}


def tool_run_bash(args):
    command = args.get("command", "")
    if not confirm("eseguire il comando: " + command):
        return {"error": "Comando annullato dall'utente."}
    try:
        p = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=120
        )
        out = ""
        if p.stdout:
            out += p.stdout
        if p.stderr:
            out += "\n[stderr]\n" + p.stderr
        return {"exit_code": p.returncode, "output": truncate(out.strip())}
    except subprocess.TimeoutExpired:
        return {"error": "Timeout: il comando ha superato i 120 secondi."}
    except Exception as e:
        return {"error": str(e)}


TOOL_IMPL = {
    "read_file": tool_read_file,
    "write_file": tool_write_file,
    "list_dir": tool_list_dir,
    "run_bash": tool_run_bash,
}


# ----------------------------------------------------------------------------
# Chiamata HTTP all'API Gemini
# ----------------------------------------------------------------------------

def call_gemini(api_key, contents):
    url = "%s/%s:generateContent" % (API_BASE, MODEL)
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "tools": TOOLS,
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("x-goog-api-key", api_key)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError("HTTP %s: %s" % (e.code, detail))
    except urllib.error.URLError as e:
        raise RuntimeError("Errore di rete: %s" % e.reason)


# ----------------------------------------------------------------------------
# Loop dell'agente
# ----------------------------------------------------------------------------

def extract_parts(response):
    """Ritorna (content_dict_del_modello, lista_di_part) o (None, None)."""
    candidates = response.get("candidates") or []
    if not candidates:
        return None, None
    content = candidates[0].get("content") or {}
    return content, content.get("parts") or []


def agent_turn(api_key, contents):
    """Esegue un turno completo: chiama il modello, gestisce i tool finche'
    non arriva una risposta testuale. Modifica 'contents' in place."""
    for _ in range(MAX_TOOL_TURNS):
        response = call_gemini(api_key, contents)

        # errore applicativo restituito dall'API
        if "error" in response:
            print("Errore API:", response["error"].get("message", response["error"]))
            return

        model_content, parts = extract_parts(response)
        if model_content is None:
            # niente candidati: forse bloccato da safety
            fb = response.get("promptFeedback")
            print("(nessuna risposta dal modello)", fb if fb else "")
            return

        # conserva il turno del modello cosi' com'e' (preserva thoughtSignature ecc.)
        contents.append(model_content)

        function_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        texts = [p["text"] for p in parts if "text" in p]

        # stampa eventuale testo
        for t in texts:
            print("\n" + t.strip())

        if not function_calls:
            return  # risposta finale, fine turno

        # esegui i tool e raccogli le risposte
        response_parts = []
        for fc in function_calls:
            name = fc.get("name", "")
            fargs = fc.get("args", {}) or {}
            print("  [tool] %s(%s)" % (name, json.dumps(fargs, ensure_ascii=False)))
            impl = TOOL_IMPL.get(name)
            if impl is None:
                result = {"error": "tool sconosciuto: " + name}
            else:
                result = impl(fargs)
            fr = {"name": name, "response": result}
            if "id" in fc:                 # Gemini 3 richiede di rimappare l'id
                fr["id"] = fc["id"]
            response_parts.append({"functionResponse": fr})

        contents.append({"role": "user", "parts": response_parts})

    print("(raggiunto il limite di passaggi tool; mi fermo)")


def main():
    api_key = load_api_key()
    if not api_key:
        first_run_help()
        sys.exit(1)

    print("== agente (%s) ==" % MODEL)
    print("Scrivi un messaggio. Comandi: /reset per pulire, /exit per uscire.\n")

    contents = []
    while True:
        try:
            user = input("tu> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user:
            continue
        if user in ("/exit", "/quit"):
            break
        if user == "/reset":
            contents = []
            print("(conversazione azzerata)")
            continue

        contents.append({"role": "user", "parts": [{"text": user}]})
        try:
            agent_turn(api_key, contents)
        except RuntimeError as e:
            print("Errore:", e)
        except KeyboardInterrupt:
            print("\n(interrotto)")
        print()


if __name__ == "__main__":
    main()
