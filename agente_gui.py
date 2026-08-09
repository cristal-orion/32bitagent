#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agente_gui.py - Agente di coding con interfaccia grafica leggera (Tkinter).

Pensato per macchine deboli/32-bit (es. Atom + 2GB, Q4OS): Tkinter e' nativo
e molto piu' leggero di un browser. Tutto il lavoro pesante e' sui server di
Google (API Gemini).

Caratteristiche:
- Sidebar con lo storico delle chat (memoria persistente su disco).
- Conversazione con stili (tu / ai / tool) e immagini mostrate a video.
- Incolla screenshot dalla clipboard (/ pulsante) o allega file immagine.
- Tool: read_file, write_file, list_dir, run_bash (con conferma a finestra).
- Personalizzazione: tema chiaro/scuro, dimensione font, modello.

Dipendenze: solo libreria standard Python + il pacchetto di sistema python3-tk.
    sudo apt install python3-tk
    (per incollare screenshot dalla clipboard: sudo apt install xclip)

Avvio:
    export GEMINI_API_KEY="la_tua_chiave"   # oppure inseriscila al primo avvio
    python3 agente_gui.py
"""

import os
import re
import sys
import json
import ssl
import time
import base64
import queue
import threading
import subprocess
import urllib.request
import urllib.error
import imaplib
import email
from email.header import decode_header

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import strumenti            # tool: file, ricerca, sistema, lavori in background

try:
    import provider_chatgpt  # provider alternativo: abbonamento ChatGPT via Codex
except Exception:
    provider_chatgpt = None

# ----------------------------------------------------------------------------
# Configurazione e percorsi
# ----------------------------------------------------------------------------

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
CONFIG_DIR = os.path.expanduser("~/.config/agente")
KEY_FILE = os.path.join(CONFIG_DIR, "api_key")
CHATS_DIR = os.path.join(CONFIG_DIR, "chats")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
SOUL_FILE = os.path.join(CONFIG_DIR, "soul.md")      # carattere/personalita'
MEMORY_FILE = os.path.join(CONFIG_DIR, "memory.md")  # memoria a lungo termine
EMAIL_CONFIG = os.path.join(CONFIG_DIR, "email.json")  # casella broodnet

DEFAULT_SOUL = (
    "# Personalita'\n\n"
    "Sei \"agente\", un assistente personale di coding che vive su un vecchio "
    "netbook.\n"
    "- Dai del tu, tono amichevole e diretto, niente fronzoli.\n"
    "- Rispondi in modo conciso e vai al punto.\n"
    "- Se non sai qualcosa, dillo o cercala sul web.\n\n"
    "Questo file definisce il mio carattere: modificalo come vuoi.\n"
)

# Elenco Gemini: non c'e' un endpoint di listing usabile senza chiave, quindi
# resta un elenco noto + i modelli che l'utente aggiunge a mano (custom_models).
MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro", "gemini-3.5-flash"]
# Elenco ChatGPT: CHIESTO AL BACKEND (provider_chatgpt.get_models(), con cache in
# ~/.config/agente/codex-models.json). Questo serve solo se il provider manca.
CODEX_MODELS_FALLBACK = ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5"]
DEFAULT_CODEX_MODEL = (provider_chatgpt.DEFAULT_MODEL if provider_chatgpt
                       else CODEX_MODELS_FALLBACK[0])

DEFAULT_SETTINGS = {
    "model": "gemini-2.5-flash",
    "theme": "aero",
    "font_size": 11,
    "thinking": "Bilanciato",
    "provider": "gemini",        # "gemini" | "chatgpt"
    "codex_model": DEFAULT_CODEX_MODEL,   # modello usato col provider ChatGPT
    # modelli aggiunti a mano dall'utente quando escono nuovi codici
    "custom_models": {"gemini": [], "chatgpt": []},
    "workdir": "",               # cartella di lavoro ("" = quella di avvio)
    "auto_safe": True,           # comandi in sola lettura senza conferma
}

# Livello di ragionamento -> thinkingBudget di Gemini (token di pensiero).
# 0 = niente ragionamento (piu' veloce/economico), -1 = dinamico (decide il modello).
THINK_LEVELS = ["Veloce", "Bilanciato", "Profondo"]
THINK_BUDGET = {"Veloce": 0, "Bilanciato": -1, "Profondo": 24576}

MAX_TOOL_TURNS = 50
MAX_OUTPUT_CHARS = 20000
THUMB_MAX_PX = 260

SYSTEM_PROMPT = (
    "Sei un assistente di coding con interfaccia grafica, su un computer Linux "
    "vecchio e poco potente. Sii conciso e diretto. Usa i tool per agire davvero "
    "invece di limitarti a descrivere.\n"
    "Come lavorare:\n"
    "- ESPLORA prima di scrivere: 'tree' o 'list_dir' per la struttura, "
    "'search_text' (grep) per trovare dove sta una cosa, 'find_files' per i nomi. "
    "Non tirare a indovinare i percorsi.\n"
    "- MODIFICA con 'edit_file' (sostituzione del solo pezzo che cambia): "
    "'write_file' riscrive tutto il file e su questa macchina e' lento e costoso, "
    "usalo solo per i file nuovi. Sui file grandi leggi a intervalli di righe.\n"
    "- COMANDI: 'run_bash'. Quelli in sola lettura partono senza chiedere; per "
    "apt, compilazioni e download usa background=true e poi il tool 'job' per "
    "seguirli, invece di aspettare col timeout. 'git' per il versionamento, "
    "'python_run' per calcoli veloci.\n"
    "- IL COMPUTER e' tuo strumento: 'system_info' per RAM/disco/batteria/"
    "temperature quando qualcosa e' lento, 'process' per trovare e chiudere chi "
    "mangia memoria, 'install_package' per i pacchetti mancanti, 'open_path' per "
    "aprire file o cartelle all'utente, 'clipboard' per gli appunti, 'notify' per "
    "avvisarlo quando un lavoro lungo finisce, 'change_dir' per spostarti.\n"
    "- GUARDA: 'screenshot' ti mostra lo schermo come immagine. Usalo per "
    "verificare col tuo occhio il risultato di un tema o di una finestra, e per "
    "capire un errore che l'utente vede a video.\n"
    "- WEB: 'web_fetch' ogni volta che l'utente da' un link, 'web_search' quando "
    "servono dati recenti.\n"
    "- MEMORIA: 'remember' per i fatti da tenere fra le conversazioni, "
    "'update_memory' per riordinarli, 'update_personality' per il tuo carattere "
    "(chiede conferma).\n"
    "Se un tool ti dice che manca un programma, proponi di installarlo. Verifica "
    "quello che fai (rileggi il file, ricontrolla l'output) prima di dire che e' "
    "fatto. Rispondi in italiano. I percorsi relativi partono dalla cartella di "
    "lavoro."
)


def read_text(path):
    try:
        with open(path, "r") as f:
            return f.read()
    except Exception:
        return ""


def ensure_personality_files():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(SOUL_FILE):
        with open(SOUL_FILE, "w") as f:
            f.write(DEFAULT_SOUL)
    if not os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, "w") as f:
            f.write("")
    if not os.path.exists(EMAIL_CONFIG):
        with open(EMAIL_CONFIG, "w") as f:
            json.dump({"address": "", "password": "",
                       "imap_host": "imap.gmail.com", "imap_port": 993},
                      f, indent=2)


# ---- Email (casella broodnet, ricezione via IMAP, solo libreria standard) ----

def load_email_config():
    try:
        with open(EMAIL_CONFIG) as f:
            cfg = json.load(f)
        if cfg.get("address") and (cfg.get("password") or cfg.get("token")):
            return cfg
    except Exception:
        pass
    return None


def _decode_mime(value):
    out = []
    for txt, enc in decode_header(value or ""):
        if isinstance(txt, bytes):
            out.append(txt.decode(enc or "utf-8", "replace"))
        else:
            out.append(txt)
    return "".join(out)


def parse_email(raw_bytes):
    """Estrae mittente, oggetto, testo e immagini allegate da una mail grezza."""
    msg = email.message_from_bytes(raw_bytes)
    text = ""
    images = []
    for part in msg.walk():
        ctype = part.get_content_type()
        disp = str(part.get("Content-Disposition") or "")
        if ctype == "text/plain" and "attachment" not in disp and not text:
            payload = part.get_payload(decode=True)
            if payload:
                text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        elif ctype.startswith("image/"):
            payload = part.get_payload(decode=True)
            if payload:
                images.append((ctype, payload))
    return {"from": _decode_mime(msg.get("From", "")),
            "subject": _decode_mime(msg.get("Subject", "")),
            "text": text.strip(), "images": images}


def fetch_new_emails(cfg, limit=10):
    """Scarica le email non lette dalla casella broodnet via IMAP (SSL)."""
    M = imaplib.IMAP4_SSL(cfg["imap_host"], int(cfg.get("imap_port", 993)))
    try:
        M.login(cfg["address"], cfg.get("password") or cfg.get("token", ""))
        M.select("INBOX")
        typ, data = M.search(None, "UNSEEN")
        ids = data[0].split() if data and data[0] else []
        out = []
        for num in ids[-limit:]:
            typ, md = M.fetch(num, "(RFC822)")
            if md and md[0]:
                out.append(parse_email(md[0][1]))
        return out
    finally:
        try:
            M.logout()
        except Exception:
            pass


def build_system_prompt():
    """System prompt = comportamento base + soul.md (carattere) + memory.md (fatti)."""
    parts = [SYSTEM_PROMPT]
    soul = read_text(SOUL_FILE).strip()
    if soul:
        parts.append("=== PERSONALITA' (definita dall'utente) ===\n" + soul)
    mem = read_text(MEMORY_FILE).strip()
    if mem:
        parts.append("=== MEMORIA A LUNGO TERMINE (ricordala tra le "
                     "conversazioni) ===\n" + mem)
    return "\n\n".join(parts)

THEMES = {
    "aero": {
        "bg": "#eae7fb", "fg": "#2b2740", "panel": "#f5f3fe", "sel": "#ddd6fb",
        "accent": "#7c5cff", "header_bg": "#8b7af2", "header_fg": "#ffffff",
        "bubble_you_bg": "#7c5cff", "bubble_you_fg": "#ffffff",
        "bubble_ai_bg": "#ffffff", "bubble_ai_fg": "#2b2740",
        "search_bg": "#ffffff", "name_fg": "#6b6485",
        "tool": "#8a7bbf", "error": "#c0392b", "entry_bg": "#ffffff",
    },
    "scuro": {
        "bg": "#1e1e1e", "fg": "#e0e0e0", "panel": "#252526", "sel": "#37373d",
        "accent": "#0e639c", "header_bg": "#2d2d30", "header_fg": "#e0e0e0",
        "bubble_you_bg": "#0e639c", "bubble_you_fg": "#ffffff",
        "bubble_ai_bg": "#2d2d2d", "bubble_ai_fg": "#e0e0e0",
        "search_bg": "#2d2d2d", "name_fg": "#888888",
        "tool": "#c5a16b", "error": "#f48771", "entry_bg": "#2d2d2d",
    },
    "chiaro": {
        "bg": "#f7f7f7", "fg": "#1e1e1e", "panel": "#ececec", "sel": "#d6e4ff",
        "accent": "#2563eb", "header_bg": "#2563eb", "header_fg": "#ffffff",
        "bubble_you_bg": "#2563eb", "bubble_you_fg": "#ffffff",
        "bubble_ai_bg": "#ffffff", "bubble_ai_fg": "#1e1e1e",
        "search_bg": "#ffffff", "name_fg": "#777777",
        "tool": "#8a6d1a", "error": "#c62828", "entry_bg": "#ffffff",
    },
}


# ----------------------------------------------------------------------------
# Impostazioni
# ----------------------------------------------------------------------------

def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r") as f:
            s.update(json.load(f))
    except Exception:
        pass
    return s


def save_settings(s):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w") as f:
            json.dump(s, f, indent=2)
    except Exception:
        pass


def load_api_key():
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        return key.strip()
    try:
        with open(KEY_FILE, "r") as f:
            return f.read().strip()
    except Exception:
        return None


def save_api_key(key):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(KEY_FILE, "w") as f:
        f.write(key.strip())


# ----------------------------------------------------------------------------
# Archivio delle chat (memoria persistente)
# ----------------------------------------------------------------------------

class ChatStore:
    def __init__(self):
        os.makedirs(CHATS_DIR, exist_ok=True)

    def _path(self, cid):
        return os.path.join(CHATS_DIR, "%s.json" % cid)

    def list(self):
        chats = []
        for name in os.listdir(CHATS_DIR):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(CHATS_DIR, name)) as f:
                    chats.append(json.load(f))
            except Exception:
                continue
        chats.sort(key=lambda c: c.get("updated", 0), reverse=True)
        return chats

    def new(self):
        cid = str(int(time.time() * 1000))
        chat = {"id": cid, "title": "Nuova chat", "updated": time.time(), "contents": []}
        self.save(chat)
        return chat

    def save(self, chat):
        chat["updated"] = time.time()
        with open(self._path(chat["id"]), "w") as f:
            json.dump(chat, f)

    def delete(self, cid):
        try:
            os.remove(self._path(cid))
        except Exception:
            pass


# ----------------------------------------------------------------------------
# Clipboard / immagini
# ----------------------------------------------------------------------------

def grab_clipboard_image():
    """Ritorna (mime, bytes) dell'immagine nella clipboard, o None."""
    cmds = []
    if os.environ.get("WAYLAND_DISPLAY"):
        cmds.append(["wl-paste", "--type", "image/png"])
    cmds.append(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"])
    for cmd in cmds:
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=10)
            if p.returncode == 0 and p.stdout:
                return ("image/png", p.stdout)
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return None


def guess_mime(path):
    ext = os.path.splitext(path)[1].lower()
    return {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    }.get(ext, "image/png")


# ----------------------------------------------------------------------------
# Tool
# ----------------------------------------------------------------------------

def _truncate(text):
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + "\n...[output troncato]"
    return text


# read_file / write_file / edit_file / list_dir / run_bash e tutti i tool di
# sistema stanno in strumenti.py (vedi TOOL_IMPL e TOOLS piu' sotto).


def tool_remember(args, confirm):
    fact = (args.get("fact") or "").strip()
    if not fact:
        return {"error": "niente da ricordare"}
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(MEMORY_FILE, "a") as f:
            f.write("- " + fact + "\n")
        return {"result": "memorizzato: " + fact}
    except Exception as e:
        return {"error": str(e)}


def tool_update_memory(args, confirm):
    # riscrive l'intera memoria: gestione autonoma, niente conferma
    content = args.get("content")
    if content is None:
        return {"error": "nessun contenuto"}
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(MEMORY_FILE, "w") as f:
            f.write(content)
        return {"result": "memoria aggiornata"}
    except Exception as e:
        return {"error": str(e)}


def tool_update_personality(args, confirm):
    # riscrive la personalita' (soul.md): SEMPRE con conferma dell'utente
    content = args.get("content")
    if content is None:
        return {"error": "nessun contenuto"}
    preview = content if len(content) <= 600 else content[:600] + "\n..."
    if not confirm("Aggiornare la mia personalita' (soul.md) cosi?\n\n" + preview):
        return {"error": "Modifica della personalita' annullata dall'utente."}
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(SOUL_FILE, "w") as f:
            f.write(content)
        return {"result": "personalita' aggiornata"}
    except Exception as e:
        return {"error": str(e)}


TOOL_IMPL = dict(strumenti.IMPL)
TOOL_IMPL.update({
    "remember": tool_remember, "update_memory": tool_update_memory,
    "update_personality": tool_update_personality,
})

# Tool gestiti dalla GUI (web via chiamata Gemini ausiliaria, memoria, carattere)
GUI_DECLARATIONS = [
    {"name": "web_search", "description": "Cerca sul web (Google) informazioni "
                       "aggiornate: notizie, fatti recenti, documentazione online.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "La query di ricerca."}},
         "required": ["query"]}},
    {"name": "web_fetch", "description": "Scarica e legge il contenuto di una "
                       "pagina web dato il suo URL. Usalo quando l'utente manda un link.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string", "description": "L'URL della pagina."}},
         "required": ["url"]}},
    {"name": "remember", "description": "Salva un'informazione nella memoria a "
                       "lungo termine, da ricordare nelle prossime conversazioni. "
                       "Usalo quando l'utente dice di ricordare qualcosa.",
     "parameters": {"type": "object", "properties": {
         "fact": {"type": "string", "description": "Il fatto da ricordare."}},
         "required": ["fact"]}},
    {"name": "update_memory", "description": "Riscrive l'INTERA memoria a lungo "
                       "termine col contenuto fornito. Usalo per riordinare, "
                       "correggere o rimuovere fatti; mantieni quelli ancora validi. "
                       "La memoria attuale e' nel system prompt.",
     "parameters": {"type": "object", "properties": {
         "content": {"type": "string", "description": "Il nuovo contenuto completo."}},
         "required": ["content"]}},
    {"name": "update_personality", "description": "Propone una modifica alla tua "
                       "personalita' (soul.md). Richiede conferma dell'utente. "
                       "Fornisci il nuovo contenuto completo del file.",
     "parameters": {"type": "object", "properties": {
         "content": {"type": "string", "description": "Il nuovo contenuto completo di soul.md."}},
         "required": ["content"]}},
]
TOOLS = [{"functionDeclarations": strumenti.DECLARATIONS + GUI_DECLARATIONS}]

# Versione dei tool nel formato Responses API (per il provider ChatGPT/Codex).
TOOLS_RESPONSES = (provider_chatgpt.tools_to_responses(TOOLS)
                   if provider_chatgpt else [])


# ----------------------------------------------------------------------------
# Chiamata API Gemini
# ----------------------------------------------------------------------------

def call_gemini(api_key, contents, model, thinking="Bilanciato", system=None):
    url = "%s/%s:generateContent" % (API_BASE, model)
    body = {
        "systemInstruction": {"parts": [{"text": system or SYSTEM_PROMPT}]},
        "contents": contents,
        "tools": TOOLS,
    }
    budget = THINK_BUDGET.get(thinking, -1)
    if "pro" in model and budget == 0:
        budget = 128   # i modelli "pro" ragionano sempre: niente budget 0
    body["generationConfig"] = {"thinkingConfig": {"thinkingBudget": budget}}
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
        try:
            msg = json.loads(detail)["error"]["message"]
        except Exception:
            msg = detail
        return {"error": {"message": "HTTP %s: %s" % (e.code, msg)}}
    except urllib.error.URLError as e:
        return {"error": {"message": "Rete: %s" % e.reason}}


def gemini_builtin_call(api_key, model, prompt, builtin):
    """Chiamata ausiliaria con SOLO un tool integrato (google_search / url_context).
    Separata dalla chiamata principale perche' i modelli 2.5 non permettono di
    combinare i tool integrati con il function calling nella stessa richiesta.
    Ritorna {"text": ..., "sources": [...]} oppure {"error": ...}."""
    url = "%s/%s:generateContent" % (API_BASE, model)
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [builtin]}
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("x-goog-api-key", api_key)
    try:
        with urllib.request.urlopen(req, context=ssl.create_default_context(),
                                    timeout=120) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"error": "HTTP %s: %s" % (e.code,
                e.read().decode("utf-8", "replace")[:300])}
    except Exception as e:
        return {"error": str(e)}
    cands = resp.get("candidates") or []
    if not cands:
        return {"error": "nessun risultato"}
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if "text" in p)
    out = {"text": _truncate(text) if text else "(nessun testo trovato)"}
    srcs = []
    gm = cands[0].get("groundingMetadata") or {}
    for ch in gm.get("groundingChunks") or []:
        w = ch.get("web") or {}
        if w.get("uri"):
            srcs.append(w["uri"])
    um = cands[0].get("urlContextMetadata") or {}
    for u in um.get("urlMetadata") or []:
        if u.get("retrievedUrl"):
            srcs.append(u["retrievedUrl"])
    if srcs:
        out["sources"] = srcs[:8]
    return out


# ----------------------------------------------------------------------------
# Applicazione GUI
# ----------------------------------------------------------------------------

class App:
    def __init__(self, root, api_key):
        self.root = root
        self.api_key = api_key
        self.settings = load_settings()
        self.store = ChatStore()
        ensure_personality_files()
        self.ui_queue = queue.Queue()
        self.auto_approve = False
        self.busy = False
        # modello che il backend dice di aver usato davvero (campo modelVersion)
        self.last_real_model = None
        self._codex_list_origin = "?"
        # cartella di lavoro condivisa con i tool + allowlist sola lettura
        try:
            strumenti.set_workdir(self.settings.get("workdir") or os.getcwd())
        except Exception:
            strumenti.set_workdir(os.path.expanduser("~"))
        self.settings["workdir"] = strumenti.get_workdir()
        strumenti.set_auto_safe(self.settings.get("auto_safe", True))
        self.pending_images = []   # [{mimeType, data(base64), thumb(PhotoImage)}]
        self.image_refs = []       # riferimenti PhotoImage mostrate (anti garbage-collect)
        self.chats = []
        self.visible = []
        self.filter_text = ""
        self.current = None
        # stato per stop generazione e conferma da tastiera
        self.cancel = threading.Event()
        self.awaiting_confirm = False
        self._confirm_holder = None
        self._confirm_ev = None
        # stato sidebar a scomparsa
        self.sidebar_visible = True
        self._was_narrow = False

        root.title("agente")
        root.geometry("980x640")
        self._build_ui()
        self._apply_theme()
        self.refresh_chat_list()
        if self.chats:
            self.open_chat(self.chats[0])
        else:
            self.open_chat(self.store.new())
            self.refresh_chat_list()
        self.root.bind("<Configure>", self._on_resize)
        self.root.bind("<Escape>", self._on_escape)
        self.root.bind("<Key>", self._confirm_keys)
        self.root.after(80, self._poll)

    # --- costruzione widget ---------------------------------------------------
    def _build_ui(self):
        self._build_menu()

        main = tk.Frame(self.root)
        main.pack(fill="both", expand=True)
        self.main = main

        # ---- sidebar ----
        side = tk.Frame(main, width=230)
        side.pack_propagate(False)
        self.app_title = tk.Label(side, text="✦  agente", anchor="w",
                                  font=("TkDefaultFont", 14, "bold"))
        self.app_title.pack(fill="x", padx=12, pady=(12, 6))
        self.search = tk.Entry(side, relief="flat")
        self.search.pack(fill="x", padx=12, pady=(0, 8), ipady=5)
        self.search.bind("<KeyRelease>", self._on_search)

        self.chat_list = tk.Listbox(side, activestyle="none", exportselection=False,
                                    borderwidth=0, highlightthickness=0)
        self.chat_list.pack(fill="both", expand=True, padx=8)
        self.chat_list.bind("<<ListboxSelect>>", self._on_select_chat)

        self.new_btn = tk.Button(side, text="+  Nuova chat", command=self.new_chat,
                                 relief="flat", font=("TkDefaultFont", 11, "bold"))
        self.new_btn.pack(fill="x", padx=12, pady=(8, 4), ipady=6)
        row = tk.Frame(side)
        row.pack(fill="x", padx=12, pady=(0, 12))
        self.rename_btn = tk.Button(row, text="Rinomina", command=self.rename_chat, relief="flat")
        self.rename_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self.del_btn = tk.Button(row, text="Elimina", command=self.delete_chat, relief="flat")
        self.del_btn.pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.side = side

        # ---- area destra (widget fissi prima, dal basso; conversazione per ultima) ----
        right = tk.Frame(main)

        bottom = tk.Frame(right)
        bottom.pack(side="bottom", fill="x", padx=12, pady=(2, 12))
        col = tk.Frame(bottom)
        col.pack(side="right", fill="y", padx=(8, 0))
        self.send_btn = tk.Button(col, text="Invia  ➤", command=self.send,
                                  relief="flat", font=("TkDefaultFont", 11, "bold"))
        self.send_btn.pack(fill="x")
        sub = tk.Frame(col)
        sub.pack(fill="x", pady=(4, 0))
        self.attach_btn = tk.Button(sub, text="File", command=self.attach_file, relief="flat")
        self.attach_btn.pack(side="left", expand=True, fill="x", padx=(0, 2))
        self.email_btn = tk.Button(sub, text="Email", command=self.check_email, relief="flat")
        self.email_btn.pack(side="left", expand=True, fill="x", padx=2)
        self.stop_btn = tk.Button(sub, text="Stop", command=self.stop,
                                  relief="flat", state="disabled")
        self.stop_btn.pack(side="left", expand=True, fill="x", padx=(2, 0))
        self.input = tk.Text(bottom, height=2, width=10, wrap="word",
                            borderwidth=0, relief="flat")
        self.input.pack(side="left", fill="both", expand=True, ipady=6)
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<Shift-Return>", lambda e: None)
        self.input.bind("<Control-v>", self._on_ctrl_v)

        # riga di stato ("sto pensando...") appena SOPRA il campo di input
        self.status = tk.Label(right, text="pronto", anchor="w")
        self.status.pack(side="bottom", fill="x", padx=12, pady=(0, 1))

        # barra di conferma comando (da tastiera, niente popup)
        self.confirm_bar = tk.Frame(right)
        self.confirm_label = tk.Label(self.confirm_bar, anchor="w", justify="left")
        self.confirm_label.pack(side="left", fill="x", padx=12, pady=6)

        self.attach_bar = tk.Frame(right)
        self.attach_bar.pack(side="bottom", fill="x", padx=12)

        # header conversazione (toggle sidebar + avatar + titolo)
        header = tk.Frame(right, height=60)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)
        self.menu_btn = tk.Button(header, text="☰", command=self.toggle_sidebar,
                                  relief="flat", font=("TkDefaultFont", 14))
        self.menu_btn.pack(side="left", padx=(10, 0))
        self.header_av = tk.Canvas(header, width=40, height=40, highlightthickness=0)
        self.header_av.pack(side="left", padx=12, pady=10)
        htxt = tk.Frame(header)
        htxt.pack(side="left", fill="y", pady=11)
        self.header_title = tk.Label(htxt, text="", anchor="w",
                                     font=("TkDefaultFont", 12, "bold"))
        self.header_title.pack(anchor="w")
        self.header_sub = tk.Label(htxt, text="", anchor="w", font=("TkDefaultFont", 9))
        self.header_sub.pack(anchor="w")
        # selettore livello di ragionamento (a destra nell'header)
        think_wrap = tk.Frame(header)
        think_wrap.pack(side="right", padx=14)
        self.think_lbl = tk.Label(think_wrap, text="Ragionamento:")
        self.think_lbl.pack(side="left", padx=(0, 6))
        self.think_var = tk.StringVar(value=self.settings.get("thinking", "Bilanciato"))
        self.think_menu = tk.OptionMenu(think_wrap, self.think_var, *THINK_LEVELS,
                                        command=self._on_think_change)
        self.think_menu.configure(relief="flat", highlightthickness=0, borderwidth=0)
        self.think_menu.pack(side="left")
        self.think_wrap = think_wrap
        self.header = header
        self.htxt = htxt

        conv_frame = tk.Frame(right)
        conv_frame.pack(side="top", fill="both", expand=True)
        self.conv = tk.Text(conv_frame, wrap="word", state="disabled", width=10,
                            padx=16, pady=12, borderwidth=0, highlightthickness=0)
        # barra un po' piu' larga: piu' facile da agguantare sullo schermo piccolo
        sb = tk.Scrollbar(conv_frame, command=self.conv.yview, width=16)
        self.conv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.conv.pack(side="left", fill="both", expand=True)
        self.conv_sb = sb
        self.right = right

        self._bind_scrolling()

        # impacchetta: sidebar a sinistra, conversazione a riempire il resto
        side.pack(side="left", fill="y")
        right.pack(side="left", fill="both", expand=True)

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="Nuova chat", command=self.new_chat)
        m_file.add_separator()
        m_file.add_command(label="Esci", command=self.root.quit)
        menubar.add_cascade(label="File", menu=m_file)

        m_set = tk.Menu(menubar, tearoff=0)

        # UNICO menu Modello: scegliere un modello imposta anche il provider.
        # (vars provider/model/codex tenute in sync per compatibilita' interna)
        s0 = load_settings()
        self.provider_var = tk.StringVar(value=s0.get("provider", "gemini"))
        self.model_var = tk.StringVar(value=s0.get("model"))
        self.codex_model_var = tk.StringVar(value=(s0.get("codex_model") or DEFAULT_CODEX_MODEL))
        self.model_pick = tk.StringVar(value=self._current_pick())
        self.m_model = tk.Menu(m_set, tearoff=0)
        m_set.add_cascade(label="Modello e provider", menu=self.m_model)
        self._rebuild_model_menu()
        m_theme = tk.Menu(m_set, tearoff=0)
        self.theme_var = tk.StringVar(value=load_settings().get("theme"))
        for th in ("aero", "scuro", "chiaro"):
            m_theme.add_radiobutton(label=th, variable=self.theme_var, value=th,
                                    command=self._on_theme_change)
        m_set.add_cascade(label="Tema", menu=m_theme)
        m_set.add_command(label="Font +", command=lambda: self._change_font(1))
        m_set.add_command(label="Font -", command=lambda: self._change_font(-1))
        m_set.add_separator()
        m_set.add_command(label="Cartella di lavoro...", command=self._change_workdir)
        self.auto_safe_var = tk.BooleanVar(value=s0.get("auto_safe", True))
        m_set.add_checkbutton(
            label="Comandi in sola lettura senza conferma",
            variable=self.auto_safe_var, command=self._on_auto_safe_change)
        m_set.add_separator()
        m_set.add_command(label="Personalita' (soul.md)...",
                          command=lambda: self._edit_file(SOUL_FILE, "Personalita'"))
        m_set.add_command(label="Memoria (memory.md)...",
                          command=lambda: self._edit_file(MEMORY_FILE, "Memoria"))
        m_set.add_command(label="Email (IMAP)...",
                          command=lambda: self._edit_file(EMAIL_CONFIG, "Email (IMAP)"))
        m_set.add_separator()
        m_set.add_command(label="Cambia chiave API (Gemini)...", command=self._change_key)
        m_set.add_command(label="Accedi a ChatGPT (Codex)...", command=self._login_chatgpt)
        m_set.add_command(label="Stato login ChatGPT", command=self._chatgpt_status)
        menubar.add_cascade(label="Impostazioni", menu=m_set)

        m_help = tk.Menu(menubar, tearoff=0)
        m_help.add_command(label="Comandi", command=self._show_help)
        m_help.add_command(label="Cosa sa fare l'agente", command=self._show_tools)
        m_help.add_command(label="Stato del computer", command=self._show_sysinfo)
        m_help.add_command(label="Lavori in background", command=self._show_jobs)
        menubar.add_cascade(label="Aiuto", menu=m_help)
        self.root.config(menu=menubar)

    # --- scorrimento con rotella e touchpad ----------------------------------
    # Tk 8.6 su X11 riceve la rotella come Button-4/5 e ha un suo binding di
    # classe che scorre "50 pixel": con le bolle di testo si muove pochissimo, e
    # con lo scorrimento a due dita del touchpad (XWayland/TDE) l'evento a volte
    # finisce su un altro widget. Quindi: binding espliciti sui widget che
    # scorrono + una rete di sicurezza su tutta la finestra che muove comunque
    # quello sotto il puntatore.
    WHEEL_UNITS = 3          # righe per scatto: 3 e' il compromesso solito

    def _bind_scrolling(self):
        for w in (self.conv, self.chat_list):
            self._bind_wheel(w)
        for seq in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            self.root.bind_all(seq, self._on_wheel_anywhere, add="+")
        # tastiera: pagina su/giu' e inizio/fine, utili anche mentre si scrive
        self.root.bind("<Prior>", lambda e: self._scroll_conv(-1, "pages"))
        self.root.bind("<Next>", lambda e: self._scroll_conv(1, "pages"))
        self.root.bind("<Control-Home>", lambda e: self._scroll_conv_to("1.0"))
        self.root.bind("<Control-End>", lambda e: self._scroll_conv_to("end"))
        self.root.bind("<Control-Prior>", lambda e: self._scroll_conv_to("1.0"))
        self.root.bind("<Control-Next>", lambda e: self._scroll_conv_to("end"))

    def _bind_wheel(self, widget):
        """Aggiunge lo scorrimento a rotella/touchpad a un widget scorrevole."""
        for seq in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            widget.bind(seq, self._on_wheel, add="+")

    def _wheel_steps(self, event):
        """Scatti (negativi = verso l'alto) a partire dall'evento, qualunque sia
        la convenzione: Button-4/5 su X11, delta su Windows/macOS/Tk 8.7."""
        num = getattr(event, "num", 0)
        if num == 4:
            return -self.WHEEL_UNITS
        if num == 5:
            return self.WHEEL_UNITS
        delta = getattr(event, "delta", 0) or 0
        if not delta:
            return 0
        if abs(delta) >= 120:               # Windows: 120 per scatto
            return -int(delta / 120) * self.WHEEL_UNITS
        return -delta                        # macOS / scorrimento fluido

    def _on_wheel(self, event):
        passi = self._wheel_steps(event)
        if not passi:
            return None
        try:
            event.widget.yview_scroll(passi, "units")
        except Exception:
            return None
        return "break"      # cosi' non parte anche il binding di classe

    def _on_wheel_anywhere(self, event):
        """Rete di sicurezza: se l'evento non e' arrivato al widget giusto,
        scorro comunque quello che sta sotto il puntatore."""
        try:
            sotto = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:
            sotto = None
        if sotto is None:
            return None
        try:
            if sotto.winfo_toplevel() is not self.root:
                return None     # finestra secondaria: se l'ha, ha il suo binding
        except Exception:
            return None
        bersaglio = None
        w = sotto
        for _ in range(6):                   # risalgo qualche livello di parent
            if w is None:
                break
            if w in (self.conv, self.chat_list):
                bersaglio = w
                break
            if w is self.input:
                return None                  # sull'input lascio fare a Tk
            try:
                w = w.master
            except Exception:
                break
        if bersaglio is None:
            # puntatore su bordi, barra di stato, header...: muovo la conversazione
            bersaglio = self.conv
        passi = self._wheel_steps(event)
        if not passi:
            return None
        try:
            bersaglio.yview_scroll(passi, "units")
        except Exception:
            return None
        return "break"

    def _scroll_conv(self, quanto, unita="pages"):
        try:
            self.conv.yview_scroll(quanto, unita)
        except Exception:
            pass
        return "break"

    def _scroll_conv_to(self, dove):
        try:
            self.conv.see(dove)
        except Exception:
            pass
        return "break"

    # --- tema / font ----------------------------------------------------------
    def _apply_theme(self):
        t = THEMES[self.settings["theme"]]
        fs = self.settings["font_size"]
        font = ("TkDefaultFont", fs)
        self.root.configure(bg=t["bg"])
        self.right.configure(bg=t["bg"])
        self.side.configure(bg=t["panel"])
        self.app_title.configure(bg=t["panel"], fg=t["accent"])
        self.search.configure(bg=t["search_bg"], fg=t["fg"], insertbackground=t["fg"], font=font)
        self.chat_list.configure(bg=t["panel"], fg=t["fg"], selectbackground=t["sel"],
                                 selectforeground=t["fg"], font=("TkDefaultFont", fs + 1),
                                 highlightthickness=0)
        for b in (self.new_btn, self.send_btn):
            b.configure(bg=t["accent"], fg="#ffffff", activebackground=t["accent"],
                        activeforeground="#ffffff", highlightthickness=0,
                        disabledforeground="#d7d0f7")
        for b in (self.rename_btn, self.del_btn, self.attach_btn, self.email_btn):
            b.configure(bg=t["panel"], fg=t["fg"], activebackground=t["sel"],
                        highlightthickness=0)
        self.stop_btn.configure(bg=t["panel"], fg=t["error"], activebackground=t["sel"],
                                highlightthickness=0, disabledforeground=t["name_fg"])
        self.menu_btn.configure(bg=t["header_bg"], fg=t["header_fg"],
                                activebackground=t["header_bg"],
                                activeforeground=t["header_fg"], highlightthickness=0)
        self.confirm_bar.configure(bg=t["accent"])
        self.confirm_label.configure(bg=t["accent"], fg="#ffffff",
                                     font=("TkDefaultFont", fs, "bold"))
        self.header.configure(bg=t["header_bg"])
        self.htxt.configure(bg=t["header_bg"])
        self.header_title.configure(bg=t["header_bg"], fg=t["header_fg"])
        self.header_sub.configure(bg=t["header_bg"], fg=t["header_fg"])
        self.header_av.configure(bg=t["header_bg"])
        self.think_wrap.configure(bg=t["header_bg"])
        self.think_lbl.configure(bg=t["header_bg"], fg=t["header_fg"])
        self.think_menu.configure(bg=t["header_bg"], fg=t["header_fg"],
                                  activebackground=t["accent"], activeforeground="#ffffff",
                                  highlightbackground=t["header_bg"])
        self.think_menu["menu"].configure(bg=t["panel"], fg=t["fg"])
        self.conv.configure(bg=t["bg"], fg=t["fg"], font=font, insertbackground=t["fg"])
        self.input.configure(bg=t["search_bg"], fg=t["fg"], font=font, insertbackground=t["fg"])
        self.status.configure(bg=t["panel"], fg=t["name_fg"])
        self.attach_bar.configure(bg=t["bg"])

        small = ("TkDefaultFont", max(8, fs - 2))
        self.conv.tag_configure("youname", justify="right", foreground=t["name_fg"],
                                font=small, spacing1=10, rmargin=16, lmargin1=130, lmargin2=130)
        self.conv.tag_configure("ainame", justify="left", foreground=t["name_fg"],
                                font=small, spacing1=10, lmargin1=10)
        self.conv.tag_configure("yoububble", justify="right", background=t["bubble_you_bg"],
                                foreground=t["bubble_you_fg"], rmargin=16, lmargin1=130,
                                lmargin2=130, borderwidth=8, relief="flat",
                                spacing1=3, spacing2=3, spacing3=12, font=font)
        self.conv.tag_configure("aibubble", justify="left", background=t["bubble_ai_bg"],
                                foreground=t["bubble_ai_fg"], lmargin1=10, lmargin2=10,
                                rmargin=130, borderwidth=8, relief="flat",
                                spacing1=3, spacing2=3, spacing3=12, font=font)
        self.conv.tag_configure("tool", foreground=t["tool"], lmargin1=12, lmargin2=12,
                                font=("TkFixedFont", max(8, fs - 1)), spacing3=4)
        self.conv.tag_configure("error", foreground=t["error"], lmargin1=12)
        # creati DOPO le bolle: hanno priorita' maggiore sul font (grassetto/mono)
        self.conv.tag_configure("bold", font=("TkDefaultFont", fs, "bold"))
        self.conv.tag_configure("mono", font=("TkFixedFont", max(8, fs - 1)))
        self.render_conversation()

    def _make_circle(self, canvas, text, bg, fg, size=40):
        canvas.delete("all")
        canvas.configure(width=size, height=size)
        canvas.create_oval(2, 2, size - 2, size - 2, fill=bg, outline="")
        canvas.create_text(size / 2.0, size / 2.0 + 1, text=text, fill=fg,
                           font=("TkDefaultFont", int(size / 2.4), "bold"))

    def _update_header(self):
        if not self.current:
            return
        t = THEMES[self.settings["theme"]]
        title = self.current.get("title", "chat") or "chat"
        initial = title.strip()[:1].upper() or "A"
        self.header_av.configure(bg=t["header_bg"])
        self._make_circle(self.header_av, initial, t["accent"], "#ffffff", 40)
        self.header_title.configure(text=title)
        prov = "ChatGPT" if self.settings.get("provider") == "chatgpt" else "Gemini"
        mod = self._active_model()
        reale = getattr(self, "last_real_model", None)
        if reale and reale != mod:
            mod = "%s → %s" % (mod, reale)      # il backend ne ha usato un altro
        wd = strumenti.get_workdir()
        casa = os.path.expanduser("~")
        if wd == casa:
            wd = "~"
        elif wd.startswith(casa + os.sep):
            wd = "~/" + os.path.relpath(wd, casa)
        if len(wd) > 34:
            wd = "..." + wd[-31:]
        self.header_sub.configure(text="agente • %s • %s • 📁 %s" % (prov, mod, wd))

    def _on_search(self, _evt):
        self.filter_text = self.search.get().strip().lower()
        self.refresh_chat_list()

    # --- sidebar a scomparsa --------------------------------------------------
    def _set_sidebar(self, show):
        if show and not self.sidebar_visible:
            self.side.pack(side="left", fill="y", before=self.right)
            self.sidebar_visible = True
        elif not show and self.sidebar_visible:
            self.side.pack_forget()
            self.sidebar_visible = False

    def toggle_sidebar(self):
        self._set_sidebar(not self.sidebar_visible)

    def _on_resize(self, evt):
        if evt.widget is not self.root:
            return
        narrow = evt.width < 600
        if narrow != self._was_narrow:
            self._was_narrow = narrow
            self._set_sidebar(not narrow)

    # --- stop generazione e conferma da tastiera ------------------------------
    def _on_escape(self, _evt=None):
        if self.awaiting_confirm:
            self._resolve_confirm("no")
        elif self.busy:
            self.stop()
        return "break"

    def _confirm_keys(self, evt):
        if not self.awaiting_confirm:
            return None
        k = evt.keysym.lower()
        if k in ("return", "kp_enter"):
            self._resolve_confirm("yes")
        elif k == "a":
            self._resolve_confirm("all")
        elif k in ("n", "escape"):
            self._resolve_confirm("no")
        else:
            return None
        return "break"

    def _resolve_confirm(self, val):
        if not self.awaiting_confirm:
            return
        self.awaiting_confirm = False
        holder, ev = self._confirm_holder, self._confirm_ev
        if val == "all":
            self.auto_approve = True
            holder["ok"] = True
        else:
            holder["ok"] = (val == "yes")
        self.confirm_bar.pack_forget()
        ev.set()
        self.input.focus_set()

    def stop(self):
        if not (self.busy or self.awaiting_confirm):
            return
        self.cancel.set()
        if self.awaiting_confirm:
            self._resolve_confirm("no")
        self.set_status("interruzione in corso...")

    def _on_theme_change(self):
        self.settings["theme"] = self.theme_var.get()
        save_settings(self.settings)
        self._apply_theme()

    def _on_model_change(self):
        self.settings["model"] = self.model_var.get()
        save_settings(self.settings)
        self._update_header()
        self.set_status("modello: " + self.settings["model"])

    def _on_codex_model_change(self):
        self.settings["codex_model"] = self.codex_model_var.get()
        save_settings(self.settings)
        self._update_header()
        self.set_status("modello ChatGPT: " + self.settings["codex_model"])

    # --- elenco modelli (dinamico, non cablato) ------------------------------
    def _custom(self, prov):
        cm = self.settings.get("custom_models") or {}
        return [m for m in (cm.get(prov) or []) if m]

    def _gemini_model_list(self):
        elenco = list(MODELS)
        for m in self._custom("gemini"):
            if m not in elenco:
                elenco.append(m)
        return elenco

    def _codex_model_list(self):
        """(lista di dict con slug/etichetta, origine dell'elenco)."""
        origine = "provider assente"
        modelli = []
        if provider_chatgpt:
            try:
                tutti, origine = provider_chatgpt.get_models()
                modelli = [{"slug": m["slug"],
                            "label": "%s  (%s)" % (m.get("display_name") or m["slug"],
                                                   m["slug"])}
                           for m in provider_chatgpt.visible_models(tutti)]
            except Exception as e:
                origine = "errore: %s" % e
        if not modelli:
            modelli = [{"slug": s, "label": s} for s in CODEX_MODELS_FALLBACK]
        noti = {m["slug"] for m in modelli}
        for s in self._custom("chatgpt"):
            if s not in noti:
                modelli.append({"slug": s, "label": s + "  (aggiunto da te)"})
        # il modello attivo deve comparire sempre, anche se il backend non lo elenca
        attivo = self.settings.get("codex_model")
        if attivo and attivo not in {m["slug"] for m in modelli}:
            modelli.insert(0, {"slug": attivo, "label": attivo + "  (in uso)"})
        return modelli, origine

    def _rebuild_model_menu(self):
        m = self.m_model
        m.delete(0, "end")
        m.add_command(label="— Gemini (chiave API) —", state="disabled")
        for mod in self._gemini_model_list():
            m.add_radiobutton(label="   " + mod, variable=self.model_pick,
                              value="gemini::" + mod, command=self._on_model_pick)
        m.add_command(label="   + altro modello Gemini (scrivi il codice)...",
                      command=lambda: self._ask_custom_model("gemini"))
        m.add_separator()
        modelli, origine = self._codex_model_list()
        m.add_command(label="— ChatGPT (abbonamento) —", state="disabled")
        for info in modelli:
            m.add_radiobutton(label="   " + info["label"], variable=self.model_pick,
                              value="chatgpt::" + info["slug"],
                              command=self._on_model_pick)
        m.add_command(label="   + altro modello ChatGPT (scrivi il codice)...",
                      command=lambda: self._ask_custom_model("chatgpt"))
        m.add_separator()
        m.add_command(label="Aggiorna elenco modelli ChatGPT",
                      command=self._refresh_codex_models)
        m.add_command(label="Modello in uso: dettagli...", command=self._show_model_info)
        self._codex_list_origin = origine
        self.model_pick.set(self._current_pick())

    def _ask_custom_model(self, prov):
        """Permette di scrivere il codice di un modello nuovo (quando Google o
        OpenAI aggiornano l'elenco e il programma non lo sa ancora)."""
        nome = "Gemini" if prov == "gemini" else "ChatGPT (Codex)"
        esempio = ("es. gemini-3.5-flash" if prov == "gemini" else "es. gpt-5.6-sol")
        codice = simpledialog.askstring(
            "Modello " + nome,
            "Codice esatto del modello (%s).\nViene salvato nell'elenco:" % esempio,
            parent=self.root)
        if codice is None:
            return
        codice = codice.strip()
        if not codice:
            return
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$", codice):
            messagebox.showerror("Modello", "Codice non valido: usa solo lettere, "
                                            "numeri, punti, trattini.")
            return
        cm = dict(self.settings.get("custom_models") or {})
        lista = list(cm.get(prov) or [])
        if codice not in lista:
            lista.append(codice)
        cm[prov] = lista
        self.settings["custom_models"] = cm
        if prov == "gemini":
            self.settings["model"] = codice
            self.model_var.set(codice)
            self.settings["provider"] = "gemini"
        else:
            self.settings["codex_model"] = codice
            self.codex_model_var.set(codice)
            if provider_chatgpt and provider_chatgpt.have_auth():
                self.settings["provider"] = "chatgpt"
        self.provider_var.set(self.settings["provider"])
        save_settings(self.settings)
        self.last_real_model = None
        self._rebuild_model_menu()
        self._update_header()
        self.set_status("modello impostato a mano: " + codice)

    def _refresh_codex_models(self):
        if not provider_chatgpt:
            messagebox.showerror("Modelli", "provider_chatgpt.py non trovato.")
            return
        if not provider_chatgpt.have_auth():
            messagebox.showwarning("Modelli", "Serve il login ChatGPT "
                                              "(codex-auth.json) per chiedere "
                                              "l'elenco al backend.")
            return
        self.set_status("chiedo l'elenco dei modelli a ChatGPT...")

        def worker():
            try:
                modelli, origine = provider_chatgpt.get_models(refresh=True)
                self.ui_queue.put(("codex_models", modelli, origine))
            except Exception as e:
                self.ui_queue.put(("codex_models_err", str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _show_model_info(self):
        prov = self.settings.get("provider", "gemini")
        righe = ["Provider:            %s" % ("ChatGPT (abbonamento, via Codex)"
                                              if prov == "chatgpt"
                                              else "Google Gemini (chiave API)"),
                 "Modello impostato:   %s" % self._active_model()]
        reale = getattr(self, "last_real_model", None)
        if reale:
            righe.append("Modello riportato:   %s%s" % (
                reale, "" if reale == self._active_model()
                else "   <-- diverso da quello impostato!"))
        else:
            righe.append("Modello riportato:   (ancora nessuna risposta in questa "
                         "sessione)")
        livello = self.settings.get("thinking", "Bilanciato")
        righe.append("Ragionamento:        %s" % livello)
        if prov == "chatgpt" and provider_chatgpt:
            slug = self._active_model()
            info = provider_chatgpt.model_info(slug)
            righe.append("Effort inviato:      %s"
                         % provider_chatgpt.effort_for(slug, livello))
            righe.append("Origine elenco:      %s"
                         % getattr(self, "_codex_list_origin", "?"))
            righe.append("Cache elenco:        %s" % provider_chatgpt.MODELS_FILE)
            if info:
                righe += ["", "Nome:                %s" % info.get("display_name"),
                          "Descrizione:         %s" % info.get("description"),
                          "Ragionamenti:        %s"
                          % "/".join(info.get("supported_efforts") or []),
                          "Contesto:            %s token" % info.get("context_window")]
            else:
                righe += ["", "Questo codice non e' nell'elenco del backend: l'ho "
                          "impostato a mano oppure l'elenco e' vecchio.",
                          "Prova 'Aggiorna elenco modelli ChatGPT'."]
        else:
            righe.append("Ragionamento inviato: thinkingBudget=%s"
                         % THINK_BUDGET.get(livello))
        self._show_text_window("Modello in uso", "\n".join(righe))

    def _current_pick(self):
        prov = self.settings.get("provider", "gemini")
        mod = ((self.settings.get("codex_model") or DEFAULT_CODEX_MODEL) if prov == "chatgpt"
               else self.settings.get("model"))
        return "%s::%s" % (prov, mod)

    def _on_model_pick(self):
        prov, mod = self.model_pick.get().split("::", 1)
        if prov == "chatgpt":
            if not provider_chatgpt or not provider_chatgpt.have_auth():
                where = provider_chatgpt.AUTH_FILE if provider_chatgpt else "?"
                messagebox.showerror(
                    "ChatGPT non disponibile",
                    "Per usare ChatGPT serve il file token qui:\n\n  %s\n\n"
                    "Sul netbook: copia la chiavetta e RINOMINALO in "
                    "'codex-auth.json' (non .txt) dentro ~/.config/agente/.\n"
                    "Poi riprova. (Resto su Gemini.)" % where)
                self.model_pick.set(self._current_pick())   # ripristina la scelta
                return
            self.settings["provider"] = "chatgpt"
            self.settings["codex_model"] = mod
            self.codex_model_var.set(mod)
        else:
            self.settings["provider"] = "gemini"
            self.settings["model"] = mod
            self.model_var.set(mod)
        self.provider_var.set(self.settings["provider"])
        save_settings(self.settings)
        self.last_real_model = None       # cambiato modello: il vecchio non vale piu'
        self._update_header()
        nome = "ChatGPT" if prov == "chatgpt" else "Gemini"
        self.set_status("ora uso: %s — %s" % (nome, mod))

    def _on_provider_change(self):
        # mantenuto per compatibilita': delega al picker unificato
        prov = self.provider_var.get()
        mod = ((self.settings.get("codex_model") or DEFAULT_CODEX_MODEL) if prov == "chatgpt"
               else self.settings.get("model"))
        self.model_pick.set("%s::%s" % (prov, mod))
        self._on_model_pick()

    def _active_model(self):
        if self.settings.get("provider") == "chatgpt":
            return (self.settings.get("codex_model") or DEFAULT_CODEX_MODEL)
        return self.settings["model"]

    def _login_chatgpt(self):
        if not provider_chatgpt:
            messagebox.showerror("ChatGPT", "provider_chatgpt.py non trovato.")
            return
        self.set_status("apro il browser per il login ChatGPT...")

        def worker():
            try:
                tokens = provider_chatgpt.login()
                self.ui_queue.put(("chatgpt_login_ok", tokens.get("account_id")))
            except Exception as e:
                self.ui_queue.put(("chatgpt_login_err", str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _chatgpt_status(self):
        if not provider_chatgpt:
            messagebox.showerror("ChatGPT", "provider_chatgpt.py non trovato.")
            return
        a = provider_chatgpt.load_auth()
        path = provider_chatgpt.AUTH_FILE
        if not a:
            messagebox.showinfo("ChatGPT", "Nessun login trovato in:\n  %s\n\n"
                                "Sul PC: \"Accedi a ChatGPT (Codex)...\".\n"
                                "Sul netbook: copia il token dalla chiavetta e "
                                "RINOMINALO in 'codex-auth.json' (non .txt) in "
                                "~/.config/agente/." % path)
            return
        left = int(a.get("expires_at", 0)) - int(time.time())
        stato = "scaduto (verra' rinnovato)" if left < 0 else "valido per ~%d min" % (left // 60)
        attivo = " — ATTIVO" if self.settings.get("provider") == "chatgpt" else \
                 " — NON attivo (selezionalo da Modello e provider)"
        messagebox.showinfo("ChatGPT", "Login presente%s.\nfile: %s\naccount_id: %s\n"
                            "access_token: %s" % (attivo, path, a.get("account_id"), stato))

    def _on_think_change(self, _val=None):
        self.settings["thinking"] = self.think_var.get()
        save_settings(self.settings)
        self.set_status("ragionamento: " + self.settings["thinking"])

    def _change_font(self, delta):
        self.settings["font_size"] = max(8, min(20, self.settings["font_size"] + delta))
        save_settings(self.settings)
        self._apply_theme()

    def _change_key(self):
        win = tk.Toplevel(self.root)
        win.title("Chiave API")
        tk.Label(win, text="Incolla la chiave Gemini:").pack(padx=10, pady=6)
        e = tk.Entry(win, width=50, show="*")
        e.pack(padx=10)
        e.focus_set()
        def ok():
            k = e.get().strip()
            if k:
                save_api_key(k)
                self.api_key = k
                self.set_status("chiave aggiornata")
            win.destroy()
        tk.Button(win, text="Salva", command=ok).pack(pady=8)

    def _edit_file(self, path, title):
        t = THEMES[self.settings["theme"]]
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry("600x460")
        win.configure(bg=t["bg"])
        tk.Label(win, text=title + "  —  " + path, anchor="w",
                 bg=t["bg"], fg=t["name_fg"]).pack(fill="x", padx=10, pady=(8, 2))
        txt = tk.Text(win, wrap="word", bg=t["search_bg"], fg=t["fg"],
                      insertbackground=t["fg"], relief="flat",
                      font=("TkDefaultFont", self.settings["font_size"]))
        txt.pack(fill="both", expand=True, padx=10, pady=4)
        txt.insert("1.0", read_text(path))
        txt.focus_set()

        def save():
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write(txt.get("1.0", "end-1c"))
                self.set_status(title + " salvata")
            except Exception as e:
                messagebox.showerror("Errore", str(e))
            win.destroy()
        tk.Button(win, text="Salva", command=save, relief="flat",
                  bg=t["accent"], fg="#ffffff").pack(pady=(2, 10), ipadx=12)

    def _show_help(self):
        messagebox.showinfo("Comandi", (
            "- Invio: invia il messaggio (Shift+Invio: a capo)\n"
            "- Ctrl+V: allega lo screenshot dalla clipboard\n"
            "- File: allega un file immagine\n"
            "- ☰ : mostra/nascondi la barra delle chat\n"
            "  (si nasconde da sola se la finestra e' stretta)\n\n"
            "Conferma comandi da tastiera:\n"
            "  Invio = approva   N/Esc = rifiuta   A = approva sempre\n"
            "- Esc / tasto Stop: ferma la generazione in corso\n\n"
            "Impostazioni > Cartella di lavoro: da dove partono i percorsi "
            "relativi e i comandi.\n"
            "Aiuto > Cosa sa fare l'agente: elenco degli strumenti."))

    def _show_tools(self):
        righe = ["L'agente puo' usare questi %d strumenti da solo:\n"
                 % len(TOOLS[0]["functionDeclarations"])]
        for d in TOOLS[0]["functionDeclarations"]:
            testo = re.sub(r"\s+", " ", d.get("description", ""))
            righe.append("• %s\n    %s" % (d["name"], testo))
        righe.append("\nCartella di lavoro: " + strumenti.get_workdir())
        righe.append("Comandi sola lettura senza conferma: %s"
                     % ("si'" if strumenti.get_auto_safe() else "no"))
        self._show_text_window("Cosa sa fare l'agente", "\n".join(righe))

    def _show_sysinfo(self):
        info = strumenti.tool_system_info({}, lambda d: True)
        testo = "\n".join("%-24s %s" % (k.replace("_", " ") + ":", v)
                          for k, v in info.items())
        if not strumenti.has_screenshot_tool():
            testo += ("\n\nATTENZIONE: nessun programma di cattura schermo. "
                      "Per far 'vedere' lo schermo all'agente:\n"
                      "  sudo apt install scrot")
        self._show_text_window("Stato del computer", testo)

    def _show_jobs(self):
        res = strumenti.tool_job({"action": "list"}, lambda d: True)
        jobs = res.get("jobs") or []
        if not jobs:
            messagebox.showinfo("Lavori in background",
                                "Nessun comando in background in questa sessione.")
            return
        righe = []
        for j in jobs:
            righe.append("[%s] %s  (%s, %d s)\n    %s" % (
                j["job_id"], j["stato"],
                "exit %s" % j["exit_code"] if j["exit_code"] is not None else "attivo",
                j["durata_s"], j["cmd"]))
        righe.append("\nI log stanno in " + strumenti.JOBS_DIR)
        self._show_text_window("Lavori in background", "\n".join(righe))

    def _show_text_window(self, titolo, testo):
        t = THEMES[self.settings["theme"]]
        win = tk.Toplevel(self.root)
        win.title(titolo)
        win.geometry("720x520")
        win.configure(bg=t["bg"])
        box = tk.Text(win, wrap="word", bg=t["entry_bg"], fg=t["fg"],
                      insertbackground=t["fg"], borderwidth=0,
                      font=("TkFixedFont", max(8, self.settings["font_size"] - 1)),
                      padx=12, pady=10)
        sb = tk.Scrollbar(win, command=box.yview, width=16)
        box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        box.pack(fill="both", expand=True, padx=(10, 0), pady=10)
        box.insert("1.0", testo)
        box.configure(state="disabled")
        self._bind_wheel(box)
        win.bind("<Prior>", lambda e: box.yview_scroll(-1, "pages"))
        win.bind("<Next>", lambda e: box.yview_scroll(1, "pages"))

    # --- cartella di lavoro e conferme ---------------------------------------
    def _change_workdir(self):
        scelta = filedialog.askdirectory(initialdir=strumenti.get_workdir(),
                                         title="Cartella di lavoro dell'agente")
        if not scelta:
            return
        self._set_workdir(scelta, salva=True)

    def _set_workdir(self, path, salva=True):
        try:
            nuovo = strumenti.set_workdir(path)
        except Exception as e:
            messagebox.showerror("Cartella di lavoro", str(e))
            return None
        self.settings["workdir"] = nuovo
        if salva:
            save_settings(self.settings)
        self._update_header()
        self.set_status("cartella di lavoro: " + nuovo)
        return nuovo

    def _on_auto_safe_change(self):
        val = bool(self.auto_safe_var.get())
        self.settings["auto_safe"] = val
        strumenti.set_auto_safe(val)
        save_settings(self.settings)
        self.set_status("comandi in sola lettura: %s"
                        % ("senza conferma" if val else "con conferma"))

    # --- gestione chat --------------------------------------------------------
    def refresh_chat_list(self):
        self.chats = self.store.list()
        ft = self.filter_text
        self.visible = [c for c in self.chats
                        if ft in c.get("title", "").lower()] if ft else list(self.chats)
        self.chat_list.delete(0, "end")
        for c in self.visible:
            self.chat_list.insert("end", "  " + c.get("title", "chat"))
        if self.current:
            for i, c in enumerate(self.visible):
                if c["id"] == self.current["id"]:
                    self.chat_list.selection_clear(0, "end")
                    self.chat_list.selection_set(i)
                    break

    def _on_select_chat(self, _evt):
        sel = self.chat_list.curselection()
        if sel and sel[0] < len(self.visible):
            c = self.visible[sel[0]]
            if not self.current or c["id"] != self.current["id"]:
                self.open_chat(c)

    def open_chat(self, chat):
        self.current = chat
        self.render_conversation()

    def new_chat(self):
        self.current = self.store.new()
        self.refresh_chat_list()
        self.open_chat(self.current)
        self.input.focus_set()

    def rename_chat(self):
        if not self.current:
            return
        win = tk.Toplevel(self.root)
        win.title("Rinomina")
        e = tk.Entry(win, width=36)
        e.insert(0, self.current.get("title", ""))
        e.pack(padx=10, pady=10)
        e.focus_set()
        def ok():
            name = e.get().strip()
            if name:
                self.current["title"] = name
                self.store.save(self.current)
                self.refresh_chat_list()
            win.destroy()
        tk.Button(win, text="OK", command=ok).pack(pady=(0, 10))

    def delete_chat(self):
        if not self.current:
            return
        if not messagebox.askyesno("Elimina", "Eliminare questa chat?"):
            return
        self.store.delete(self.current["id"])
        self.refresh_chat_list()
        if self.chats:
            self.open_chat(self.chats[0])
        else:
            self.new_chat()

    # --- rendering conversazione ---------------------------------------------
    def render_conversation(self):
        if not self.current:
            return
        self._update_header()
        self.image_refs = []
        self.conv.configure(state="normal")
        self.conv.delete("1.0", "end")
        for c in self.current.get("contents", []):
            role = c.get("role")
            for part in c.get("parts", []):
                if "text" in part and part["text"].strip():
                    if role == "user":
                        self.conv.insert("end", "Tu\n", "youname")
                        self._insert_rich(part["text"].strip(), "yoububble")
                    else:
                        self.conv.insert("end", "agente\n", "ainame")
                        self._insert_rich(part["text"].strip(), "aibubble")
                elif "functionCall" in part:
                    fc = part["functionCall"]
                    self.conv.insert("end", "  ⚙ %s(%s)\n" % (
                        fc.get("name"), json.dumps(fc.get("args", {}), ensure_ascii=False)), "tool")
                elif "functionResponse" in part:
                    resp = part["functionResponse"].get("response", {})
                    txt = json.dumps(resp, ensure_ascii=False)
                    if len(txt) > 300:
                        txt = txt[:300] + "..."
                    self.conv.insert("end", "  ↳ %s\n" % txt, "tool")
                elif "inlineData" in part:
                    self._insert_image(part["inlineData"].get("data", ""))
        self.conv.configure(state="disabled")
        self.conv.see("end")

    _MD = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`")

    def _insert_rich(self, text, base):
        """Inserisce testo nella bolla 'base' interpretando **grassetto**, `mono`
        e i punti elenco (* / -). Niente asterischi a vista."""
        out = []
        for ln in text.split("\n"):
            stripped = ln.lstrip()
            if stripped[:2] in ("* ", "- "):
                ln = ln[:len(ln) - len(stripped)] + "•  " + stripped[2:]
            out.append(ln)
        text = "\n".join(out)

        self.conv.insert("end", " ", base)
        pos = 0
        for m in self._MD.finditer(text):
            if m.start() > pos:
                self.conv.insert("end", text[pos:m.start()], base)
            if m.group(1) is not None:
                self.conv.insert("end", m.group(1), (base, "bold"))
            else:
                self.conv.insert("end", m.group(2), (base, "mono"))
            pos = m.end()
        if pos < len(text):
            self.conv.insert("end", text[pos:], base)
        self.conv.insert("end", " \n", base)

    def _insert_image(self, b64data):
        try:
            img = tk.PhotoImage(data=b64data)
            w = img.width()
            if w > THUMB_MAX_PX:
                factor = max(1, int(w / THUMB_MAX_PX) + 1)
                img = img.subsample(factor, factor)
            self.image_refs.append(img)
            self.conv.image_create("end", image=img)
            self.conv.insert("end", "\n\n")
        except Exception:
            self.conv.insert("end", "  [immagine allegata]\n\n", "tool")

    # --- allegati immagini ----------------------------------------------------
    def _add_pending(self, mime, raw_bytes):
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        thumb = None
        if mime == "image/png":
            try:
                im = tk.PhotoImage(data=b64)
                f = max(1, int(im.width() / 48) + 1)
                thumb = im.subsample(f, f)
            except Exception:
                thumb = None
        self.pending_images.append({"mimeType": mime, "data": b64, "thumb": thumb})
        self._render_attachments()

    def _render_attachments(self):
        for w in self.attach_bar.winfo_children():
            w.destroy()
        if not self.pending_images:
            return
        tk.Label(self.attach_bar, text="Allegati:", bg=THEMES[self.settings["theme"]]["bg"],
                 fg=THEMES[self.settings["theme"]]["fg"]).pack(side="left")
        for idx, img in enumerate(self.pending_images):
            if img.get("thumb") is not None:
                lbl = tk.Label(self.attach_bar, image=img["thumb"])
                lbl.image = img["thumb"]
            else:
                lbl = tk.Label(self.attach_bar, text="[img]")
            lbl.pack(side="left", padx=2)
        tk.Button(self.attach_bar, text="x", command=self._clear_attachments).pack(side="left", padx=4)

    def _clear_attachments(self):
        self.pending_images = []
        self._render_attachments()

    def paste_image(self):
        got = grab_clipboard_image()
        if not got:
            messagebox.showwarning("Clipboard", (
                "Nessuna immagine nella clipboard.\n\n"
                "Serve 'xclip' (X11) o 'wl-paste' (Wayland):\n"
                "  sudo apt install xclip"))
            return
        self._add_pending(got[0], got[1])
        self.set_status("screenshot allegato")

    def _on_ctrl_v(self, _evt):
        # se c'e' un'immagine in clipboard la allega, altrimenti lascia incollare il testo
        got = grab_clipboard_image()
        if got:
            self._add_pending(got[0], got[1])
            self.set_status("screenshot allegato")
            return "break"
        return None

    def attach_file(self):
        path = filedialog.askopenfilename(
            title="Allega immagine",
            filetypes=[("Immagini", "*.png *.jpg *.jpeg *.gif *.webp *.bmp"), ("Tutti", "*.*")])
        if not path:
            return
        try:
            with open(path, "rb") as f:
                self._add_pending(guess_mime(path), f.read())
            self.set_status("immagine allegata: " + os.path.basename(path))
        except Exception as e:
            messagebox.showerror("Errore", str(e))

    # --- email (casella broodnet) --------------------------------------------
    def check_email(self):
        if self.busy:
            return
        cfg = load_email_config()
        if not cfg:
            messagebox.showinfo(
                "Email da configurare",
                "Apri  Impostazioni -> Email  e inserisci 'address' e 'password' "
                "(per Gmail: una app-password), poi riprova.")
            return
        self.email_btn.configure(state="disabled")
        self.set_status("controllo email...")
        threading.Thread(target=self._email_worker, args=(cfg,), daemon=True).start()

    def _email_worker(self, cfg):
        try:
            emails = fetch_new_emails(cfg)
            self.ui_queue.put(("email", emails))
        except Exception as e:
            self.ui_queue.put(("email_error", str(e)))

    def _load_emails(self, emails):
        self.email_btn.configure(state="normal")
        if not emails:
            self.set_status("nessuna email nuova")
            return
        texts = []
        nimg = 0
        for m in emails:
            head = "[Email da %s — %s]" % (m["from"], m["subject"] or "(senza oggetto)")
            texts.append(head + (("\n" + m["text"]) if m["text"] else ""))
            for mime, raw in m["images"]:
                self._add_pending(mime, raw)
                nimg += 1
        self.input.delete("1.0", "end")
        self.input.insert("1.0", "\n\n".join(texts))
        self.set_status("%d email, %d immagini caricate — rivedi e premi Invia"
                        % (len(emails), nimg))

    # --- invio ed esecuzione del turno ---------------------------------------
    def _on_return(self, _evt):
        if self.awaiting_confirm:
            self._resolve_confirm("yes")
            return "break"
        self.send()
        return "break"

    def set_status(self, text):
        self.status.configure(text=text)

    def send(self):
        if self.busy:
            return
        text = self.input.get("1.0", "end").strip()
        if not text and not self.pending_images:
            return
        parts = []
        for img in self.pending_images:
            parts.append({"inlineData": {"mimeType": img["mimeType"], "data": img["data"]}})
        if text:
            parts.append({"text": text})
        self.current.setdefault("contents", []).append({"role": "user", "parts": parts})

        # titolo automatico dalla prima frase
        if self.current.get("title", "Nuova chat") == "Nuova chat" and text:
            self.current["title"] = (text[:32] + "...") if len(text) > 32 else text
            self.refresh_chat_list()

        self.pending_images = []
        self._render_attachments()
        self.input.delete("1.0", "end")
        self.store.save(self.current)
        self.render_conversation()

        self.busy = True
        self.cancel.clear()
        self.send_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.set_status("sto pensando...")
        chat = self.current
        threading.Thread(target=self._worker, args=(chat,), daemon=True).start()

    def _build_system(self):
        """Prompt di sistema completo. Ricostruito prima di OGNI chiamata: cosi'
        identita' del modello, cartella di lavoro e memoria sono sempre aggiornati
        (il modello reale si conosce solo dopo la prima risposta)."""
        prov = self.settings.get("provider", "gemini")
        nome = ("ChatGPT (abbonamento, via Codex)" if prov == "chatgpt"
                else "Google Gemini (API)")
        impostato = self._active_model()
        # identita': il modello IMPOSTATO piu' quello che il backend ha davvero
        # riportato (campo modelVersion), che e' la verita'
        ident = ("\n\n=== PROVIDER ATTUALE ===\nStai girando tramite %s. Modello "
                 "impostato: '%s'." % (nome, impostato))
        reale = self.last_real_model
        if reale:
            ident += (" Il backend ha riportato di aver usato '%s'%s." % (
                reale, "" if reale == impostato
                else " (DIVERSO da quello impostato: se ti chiedono che modello "
                     "sei, vale questo)"))
        else:
            ident += (" Il backend non ha ancora riportato nulla in questa "
                      "sessione: se non sei sicuro di quale modello sei, dillo "
                      "invece di inventare.")
        if prov == "chatgpt" and provider_chatgpt:
            livello = self.settings.get("thinking", "Bilanciato")
            ident += (" Livello di ragionamento: %s (effort '%s')."
                      % (livello, provider_chatgpt.effort_for(impostato, livello)))
        ident += (" Non tirare a indovinare la tua identita' da quello che "
                  "ricordi dell'addestramento: usa questi dati.")
        ambiente = ("\n\n=== AMBIENTE ===\nCartella di lavoro: %s\nSistema: %s\n"
                    "Catture schermo: %s"
                    % (strumenti.get_workdir(), strumenti.env_summary(),
                       "disponibili" if strumenti.has_screenshot_tool()
                       else "NON disponibili (proponi 'sudo apt install scrot')"))
        return build_system_prompt() + ident + ambiente

    def _worker(self, chat):
        contents = chat["contents"]
        try:
            for _ in range(MAX_TOOL_TURNS):
                if self.cancel.is_set():
                    break
                system = self._build_system()
                if self.settings.get("provider") == "chatgpt":
                    if not provider_chatgpt:
                        self.ui_queue.put(("error", "provider_chatgpt.py non trovato"))
                        break
                    resp = provider_chatgpt.call(
                        contents, (self.settings.get("codex_model") or DEFAULT_CODEX_MODEL),
                        self.settings.get("thinking", "Bilanciato"), system,
                        TOOLS_RESPONSES, cancel=self.cancel,
                        cache_key="chat-" + str(chat.get("id", "")))
                else:
                    resp = call_gemini(self.api_key, contents, self.settings["model"],
                                       self.settings.get("thinking", "Bilanciato"), system)
                # il backend riporta il modello davvero usato: cosi' l'header non
                # mostra un nome inventato dalle impostazioni
                reale = resp.get("modelVersion")
                if reale and reale != self.last_real_model:
                    self.last_real_model = reale
                    self.ui_queue.put(("real_model", reale))
                if "error" in resp:
                    self.ui_queue.put(("error", resp["error"].get("message", "errore")))
                    break
                cands = resp.get("candidates") or []
                if not cands:
                    self.ui_queue.put(("error", "nessuna risposta (forse bloccata dai filtri)"))
                    break
                mc = cands[0].get("content") or {}
                contents.append(mc)
                self.ui_queue.put(("render", chat))
                parts = mc.get("parts") or []
                fcs = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fcs:
                    break
                resp_parts = []
                immagini = []
                for fc in fcs:
                    name = fc.get("name", "")
                    args = fc.get("args", {}) or {}
                    if name == "web_search":
                        result = self._web_search(args.get("query", ""))
                    elif name == "web_fetch":
                        result = self._web_fetch(args.get("url", ""))
                    else:
                        impl = TOOL_IMPL.get(name)
                        result = (impl(args, self._confirm) if impl
                                  else {"error": "tool sconosciuto: " + name})
                    # un tool puo' restituire un'immagine (es. screenshot): non
                    # entra nel functionResponse ma in un messaggio a parte, cosi'
                    # il modello la vede davvero.
                    if isinstance(result, dict) and "_image" in result:
                        img = result.pop("_image")
                        if img.get("data"):
                            immagini.append((name, img))
                    if name == "change_dir" and isinstance(result, dict) \
                            and result.get("workdir"):
                        self.settings["workdir"] = result["workdir"]
                        save_settings(self.settings)
                        self.ui_queue.put(("workdir", result["workdir"]))
                    fr = {"name": name, "response": result}
                    if "id" in fc:
                        fr["id"] = fc["id"]
                    resp_parts.append({"functionResponse": fr})
                contents.append({"role": "user", "parts": resp_parts})
                for name, img in immagini:
                    contents.append({"role": "user", "parts": [
                        {"text": "[immagine prodotta dal tool %s]" % name},
                        {"inlineData": img}]})
                self.ui_queue.put(("render", chat))
        except Exception as e:
            self.ui_queue.put(("error", str(e)))
        self.ui_queue.put(("done", chat))

    def _web_search(self, query):
        if self.cancel.is_set():
            return {"error": "interrotto"}
        if not self.api_key:
            return {"error": "ricerca web non disponibile: serve una chiave Gemini "
                    "(Impostazioni > Cambia chiave API)."}
        if not query.strip():
            return {"error": "query vuota"}
        return gemini_builtin_call(
            self.api_key, self.settings["model"],
            "Cerca sul web e rispondi con informazioni aggiornate, citando le "
            "fonti. Ricerca: " + query,
            {"google_search": {}})

    def _web_fetch(self, url):
        if self.cancel.is_set():
            return {"error": "interrotto"}
        if not self.api_key:
            return {"error": "lettura web non disponibile: serve una chiave Gemini "
                    "(Impostazioni > Cambia chiave API)."}
        if not url.strip():
            return {"error": "url vuoto"}
        return gemini_builtin_call(
            self.api_key, self.settings["model"],
            "Leggi il contenuto di questa pagina e riportane il testo principale "
            "(informazioni, dati, eventuale codice). URL: " + url,
            {"url_context": {}})

    def _confirm(self, desc):
        if self.cancel.is_set():
            return False
        if self.auto_approve:
            return True
        holder = {}
        ev = threading.Event()
        self.ui_queue.put(("confirm", desc, holder, ev))
        ev.wait()
        return holder.get("ok", False)

    # --- loop di polling dalla coda ------------------------------------------
    def _poll(self):
        try:
            while True:
                ev = self.ui_queue.get_nowait()
                kind = ev[0]
                if kind == "render":
                    if self.current and ev[1]["id"] == self.current["id"]:
                        self.render_conversation()
                elif kind == "done":
                    self.busy = False
                    self.send_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.set_status("interrotto" if self.cancel.is_set() else "pronto")
                    self.store.save(ev[1])
                elif kind == "error":
                    self.set_status("Errore: " + ev[1])
                    self._append_error(ev[1])
                elif kind == "email":
                    self._load_emails(ev[1])
                elif kind == "email_error":
                    self.email_btn.configure(state="normal")
                    self.set_status("Errore email: " + ev[1])
                    messagebox.showerror("Errore email", ev[1])
                elif kind == "workdir":
                    self._update_header()
                    self.set_status("cartella di lavoro: " + ev[1])
                elif kind == "real_model":
                    self._update_header()
                elif kind == "codex_models":
                    self._rebuild_model_menu()
                    self._update_header()
                    visibili = [m for m in ev[1]
                                if m.get("visibility", "list") == "list"]
                    self.set_status("elenco modelli aggiornato (%d) — %s"
                                    % (len(visibili), ev[2]))
                    messagebox.showinfo(
                        "Modelli ChatGPT",
                        "Elenco aggiornato dal backend (%s).\n\n%s\n\nSalvato in %s"
                        % (ev[2],
                           "\n".join("  %s — %s" % (m["slug"],
                                                    m.get("description", ""))
                                     for m in visibili),
                           provider_chatgpt.MODELS_FILE))
                elif kind == "codex_models_err":
                    self.set_status("elenco modelli non aggiornato")
                    messagebox.showerror("Modelli ChatGPT",
                                         "Non ho potuto aggiornare l'elenco:\n" + ev[1])
                elif kind == "confirm":
                    self._handle_confirm(ev[1], ev[2], ev[3])
                elif kind == "chatgpt_login_ok":
                    self.provider_var.set("chatgpt")
                    self.settings["provider"] = "chatgpt"
                    save_settings(self.settings)
                    self.model_pick.set(self._current_pick())
                    self._update_header()
                    self.set_status("login ChatGPT riuscito")
                    messagebox.showinfo("ChatGPT", "Login riuscito!\naccount_id: %s\n\n"
                                        "Per il netbook: copia ~/.config/agente/"
                                        "codex-auth.json sul netbook." % ev[1])
                elif kind == "chatgpt_login_err":
                    self.set_status("login ChatGPT fallito")
                    messagebox.showerror("ChatGPT", "Login fallito:\n" + ev[1])
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _append_error(self, msg):
        self.conv.configure(state="normal")
        self.conv.insert("end", "  [errore] %s\n\n" % msg, "error")
        self.conv.configure(state="disabled")
        self.conv.see("end")

    def _handle_confirm(self, desc, holder, ev):
        # conferma inline da tastiera (niente popup)
        self._confirm_holder = holder
        self._confirm_ev = ev
        self.awaiting_confirm = True
        # tiene le righe (utile per le anteprime di edit_file) ma le limita
        righe = [ln if len(ln) <= 150 else ln[:150] + " ..."
                 for ln in desc.split("\n")][:7]
        self.confirm_label.configure(
            text="⚠  " + "\n    ".join(righe)
            + "\n[Invio] approva     [N o Esc] rifiuta     [A] approva sempre")
        # before=attach_bar: deve stare nell'ordine di pack PRIMA della
        # conversazione (expand), altrimenti non riceve spazio e resta invisibile.
        self.confirm_bar.pack(side="bottom", fill="x", before=self.attach_bar)
        self.root.focus_set()


# ----------------------------------------------------------------------------
# Primo avvio: richiesta chiave
# ----------------------------------------------------------------------------

def ask_api_key(root):
    win = tk.Toplevel(root)
    win.title("Benvenuto")
    tk.Label(win, text=(
        "Serve una chiave API Gemini.\n"
        "Creala su https://aistudio.google.com/apikey\n"
        "(dal telefono o da un altro PC) e incollala qui:"),
        justify="left").pack(padx=16, pady=10)
    e = tk.Entry(win, width=50, show="*")
    e.pack(padx=16)
    e.focus_set()
    result = {"key": None}
    def ok():
        k = e.get().strip()
        if k:
            save_api_key(k)
            result["key"] = k
        win.destroy()
    tk.Button(win, text="Salva e continua", command=ok).pack(pady=12)
    win.grab_set()
    root.wait_window(win)
    return result["key"]


def main():
    root = tk.Tk()
    api_key = load_api_key()
    # Se uso il provider ChatGPT e ho gia' un login Codex, posso partire anche
    # senza chiave Gemini (le tool web resteranno disabilitate finche' non la metto).
    s = load_settings()
    chatgpt_ready = (s.get("provider") == "chatgpt" and provider_chatgpt
                     and provider_chatgpt.have_auth())
    if not api_key and not chatgpt_ready:
        root.withdraw()
        api_key = ask_api_key(root)
        if not api_key:
            return
        root.deiconify()
    App(root, api_key)
    root.mainloop()


if __name__ == "__main__":
    main()
