#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agente_semplice.py - Mini agente di coding da terminale per macchine deboli/32-bit.

- Solo libreria standard di Python (urllib, json, subprocess). Nessun pip.
- Parla con l'API Gemini di Google (generateContent + function calling).
- Tool condivisi con la GUI (strumenti.py): file, ricerca, comandi anche in
  background, stato del sistema, processi, apt... I comandi in sola lettura
  partono senza chiedere, gli altri chiedono conferma.

Uso:
    export GEMINI_API_KEY="la_tua_chiave"      # oppure ~/.config/agente/api_key
    python3 agente.py

Comandi della REPL: /reset  /cd <cartella>  /strumenti  /info  /lavori
                    /conferme  /exit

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

import strumenti   # tool condivisi con la versione grafica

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
    "vecchio e poco potente. Sii conciso e diretto. Usa i tool per agire davvero "
    "invece di descrivere.\n"
    "- Esplora prima di scrivere: 'tree'/'list_dir' per la struttura, "
    "'search_text' per trovare le cose, 'find_files' per i nomi.\n"
    "- Modifica con 'edit_file' (sostituisce solo il pezzo che cambia): "
    "'write_file' riscrive tutto ed e' lento su questa macchina.\n"
    "- Comandi lunghi (apt, compilazioni, download): 'run_bash' con "
    "background=true e poi il tool 'job' per seguirli.\n"
    "- Il computer e' tuo strumento: 'system_info', 'process', "
    "'install_package', 'open_path', 'notify', 'change_dir'.\n"
    "Verifica quello che fai prima di dire che e' fatto. Rispondi in italiano. "
    "I percorsi relativi partono dalla cartella di lavoro."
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

TOOLS = [{"functionDeclarations": strumenti.DECLARATIONS}]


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
    return strumenti.truncate(text, MAX_OUTPUT_CHARS)


TOOL_IMPL = strumenti.IMPL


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
        immagini = []
        for fc in function_calls:
            name = fc.get("name", "")
            fargs = fc.get("args", {}) or {}
            print("  [tool] %s(%s)" % (name, json.dumps(fargs, ensure_ascii=False)))
            impl = TOOL_IMPL.get(name)
            if impl is None:
                result = {"error": "tool sconosciuto: " + name}
            else:
                result = impl(fargs, confirm)
            # un tool puo' restituire un'immagine (screenshot): va in un
            # messaggio a parte, non dentro il functionResponse
            if isinstance(result, dict) and "_image" in result:
                img = result.pop("_image")
                if img.get("data"):
                    immagini.append((name, img))
            fr = {"name": name, "response": result}
            if "id" in fc:                 # Gemini 3 richiede di rimappare l'id
                fr["id"] = fc["id"]
            response_parts.append({"functionResponse": fr})

        contents.append({"role": "user", "parts": response_parts})
        for name, img in immagini:
            contents.append({"role": "user", "parts": [
                {"text": "[immagine prodotta dal tool %s]" % name},
                {"inlineData": img}]})

    print("(raggiunto il limite di passaggi tool; mi fermo)")


def main():
    api_key = load_api_key()
    if not api_key:
        first_run_help()
        sys.exit(1)

    print("== agente (%s) ==" % MODEL)
    print("Cartella di lavoro: %s" % strumenti.get_workdir())
    print("Comandi: /reset azzera, /cd <cartella>, /strumenti, /info, /lavori, "
          "/conferme, /exit\n")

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
        if user.startswith("/cd"):
            arg = user[3:].strip() or "~"
            try:
                print("cartella di lavoro:", strumenti.set_workdir(arg))
            except Exception as e:
                print("errore:", e)
            continue
        if user == "/strumenti":
            print(strumenti.describe())
            continue
        if user == "/info":
            for k, v in strumenti.tool_system_info({}, confirm).items():
                print("  %-24s %s" % (k.replace("_", " ") + ":", v))
            continue
        if user == "/lavori":
            jobs = strumenti.tool_job({"action": "list"}, confirm).get("jobs") or []
            if not jobs:
                print("(nessun lavoro in background)")
            for j in jobs:
                print("  [%s] %-9s %4d s  %s" % (j["job_id"], j["stato"],
                                                 j["durata_s"], j["cmd"]))
            continue
        if user == "/conferme":
            strumenti.set_auto_safe(not strumenti.get_auto_safe())
            print("comandi in sola lettura: %s" % (
                "senza conferma" if strumenti.get_auto_safe() else "con conferma"))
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
