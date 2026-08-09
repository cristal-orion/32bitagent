#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""provider_chatgpt.py — provider alternativo che usa l'abbonamento ChatGPT
(Plus/Pro) tramite il flusso OAuth di Codex, invece dell'API Gemini a consumo.

SOLO libreria standard di Python (urllib, json, base64, hashlib, http.server...)
cosi' gira anche sul netbook Acer 32-bit. Nessun pip, nessun Node.

Strategia consigliata (scelta dall'utente):
  1. Fai il login sul PC principale:   python3 provider_chatgpt.py login
     (apre il browser, login OpenAI, salva ~/.config/agente/codex-auth.json)
  2. Copia codex-auth.json sul netbook in ~/.config/agente/
  3. Il netbook rinnova da solo l'access_token col refresh_token (niente browser).

Valori OAuth/endpoint verificati sul client ufficiale Codex e sul plugin
opencode-openai-codex-auth (giugno 2026).

NOTA ToS: gli endpoint chatgpt.com/backend-api/codex/* sono API private di
OpenAI: uso personale, non commerciale. Possono cambiare senza preavviso.
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

# ----------------------------------------------------------------------------
# Costanti OAuth / endpoint (verificate sul sorgente reale)
# ----------------------------------------------------------------------------

CONFIG_DIR = os.path.expanduser("~/.config/agente")
AUTH_FILE = os.path.join(CONFIG_DIR, "codex-auth.json")
MODELS_FILE = os.path.join(CONFIG_DIR, "codex-models.json")   # cache elenco modelli

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
# Codex registra sia 1455 sia 1457: si prova 1455 e si ripiega su 1457
# (utile se 1455 e' occupata, es. da browseros sul PC principale).
REDIRECT_PORTS = (1455, 1457)
REDIRECT_PORT = REDIRECT_PORTS[0]
def _redirect_uri(port):
    return "http://localhost:%d/auth/callback" % port
REDIRECT_URI = _redirect_uri(REDIRECT_PORT)
SCOPE = "openid profile email offline_access"

RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
ORIGINATOR = "codex_cli_rs"
USER_AGENT = "codex_cli_rs/0.0.0 (agente; Linux)"

JWT_AUTH_CLAIM = "https://api.openai.com/auth"

# margine prima della scadenza per rinnovare il token (secondi)
REFRESH_MARGIN = 120

MODELS_URL = "https://chatgpt.com/backend-api/codex/models?client_version=0.0.0"

# Livello di ragionamento (stesso selettore di Gemini) -> reasoning.effort.
# Il valore viene poi verificato contro gli effort che il modello dichiara di
# supportare (vedi effort_for): i modelli nuovi ne hanno di piu' (max, ultra).
EFFORT = {"Veloce": "low", "Bilanciato": "medium", "Profondo": "high"}
EFFORT_SCALE = ["low", "medium", "high", "xhigh", "max", "ultra"]

# L'elenco dei modelli NON e' cablato nel codice: si chiede al backend con
# get_models() e si tiene in cache in MODELS_FILE. Questo e' solo il paracadute
# per il primo avvio senza rete (aggiornato ad agosto 2026).
FALLBACK_MODELS = [
    {"slug": "gpt-5.6-sol", "display_name": "GPT-5.6-Sol", "priority": 1,
     "description": "Modello di punta per il coding agentico.",
     "supported_efforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
     "default_effort": "low"},
    {"slug": "gpt-5.6-terra", "display_name": "GPT-5.6-Terra", "priority": 2,
     "description": "Equilibrato, per il lavoro di ogni giorno.",
     "supported_efforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
     "default_effort": "medium"},
    {"slug": "gpt-5.6-luna", "display_name": "GPT-5.6-Luna", "priority": 3,
     "description": "Veloce ed economico.",
     "supported_efforts": ["low", "medium", "high", "xhigh", "max"],
     "default_effort": "medium"},
    {"slug": "gpt-5.5", "display_name": "GPT-5.5", "priority": 7,
     "description": "Frontiera per coding e ricerca complessi.",
     "supported_efforts": ["low", "medium", "high", "xhigh"],
     "default_effort": "medium"},
    {"slug": "gpt-5.4", "display_name": "GPT-5.4", "priority": 16,
     "description": "Solido per il coding quotidiano.",
     "supported_efforts": ["low", "medium", "high", "xhigh"],
     "default_effort": "medium"},
    {"slug": "gpt-5.4-mini", "display_name": "GPT-5.4-Mini", "priority": 23,
     "description": "Piccolo e rapido, per compiti semplici.",
     "supported_efforts": ["low", "medium", "high", "xhigh"],
     "default_effort": "medium"},
]
MODELS = [m["slug"] for m in FALLBACK_MODELS]      # compatibilita'
DEFAULT_MODEL = FALLBACK_MODELS[0]["slug"]
MODELS_MAX_AGE = 24 * 3600      # ricontrolla il backend una volta al giorno

MAX_OUTPUT_CHARS = 20000


# ----------------------------------------------------------------------------
# Utility base64url / PKCE / JWT
# ----------------------------------------------------------------------------

def _b64url(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def make_pkce():
    """Ritorna (verifier, challenge) per PKCE S256."""
    verifier = _b64url(secrets.token_bytes(64))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def decode_jwt(token):
    """Decodifica il payload di un JWT (senza verificare la firma)."""
    parts = token.split(".")
    if len(parts) < 2:
        raise ValueError("JWT malformato")
    payload = parts[1]
    payload += "=" * (-len(payload) % 4)  # padding base64url
    return json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))


def extract_account_id(access_token, id_token=None):
    """Estrae il chatgpt_account_id dai token (fallback a piu' livelli)."""
    for tok in (id_token, access_token):
        if not tok:
            continue
        try:
            p = decode_jwt(tok)
        except Exception:
            continue
        if p.get("chatgpt_account_id"):
            return p["chatgpt_account_id"]
        auth = p.get(JWT_AUTH_CLAIM) or {}
        if auth.get("chatgpt_account_id"):
            return auth["chatgpt_account_id"]
        orgs = auth.get("organizations") or []
        if orgs and isinstance(orgs[0], dict) and orgs[0].get("id"):
            return orgs[0]["id"]
    return None


# ----------------------------------------------------------------------------
# Storage dei token
# ----------------------------------------------------------------------------

def load_auth():
    try:
        with open(AUTH_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return None


def save_auth(data):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = AUTH_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, AUTH_FILE)
    try:
        os.chmod(AUTH_FILE, 0o600)
    except Exception:
        pass


def have_auth():
    a = load_auth()
    return bool(a and a.get("refresh_token"))


# ----------------------------------------------------------------------------
# HTTP helper
# ----------------------------------------------------------------------------

def _ctx():
    return ssl.create_default_context()


def _post_form(url, fields, timeout=60):
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Accept", "application/json")
    with urllib.request.urlopen(req, context=_ctx(), timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _tokens_from_response(j, prev=None):
    """Costruisce il dict da salvare a partire dalla risposta token."""
    access = j.get("access_token")
    refresh = j.get("refresh_token") or (prev or {}).get("refresh_token")
    id_token = j.get("id_token") or (prev or {}).get("id_token")
    expires_in = j.get("expires_in") or 3600
    account_id = extract_account_id(access, id_token) or (prev or {}).get("account_id")
    return {
        "access_token": access,
        "refresh_token": refresh,
        "id_token": id_token,
        "account_id": account_id,
        "expires_at": int(time.time()) + int(expires_in),
    }


# ----------------------------------------------------------------------------
# LOGIN (PKCE, browser, mini-server su localhost:1455) — da fare sul PC
# ----------------------------------------------------------------------------

class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    result = {}  # condiviso a livello di classe per il server "one-shot"

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/auth/callback":
            self.send_response(404)
            self.end_headers()
            return
        params = urllib.parse.parse_qs(parsed.query)
        _CallbackHandler.result = {
            "code": (params.get("code") or [None])[0],
            "state": (params.get("state") or [None])[0],
            "error": (params.get("error") or [None])[0],
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        ok = _CallbackHandler.result.get("code") and not _CallbackHandler.result.get("error")
        msg = ("Accesso riuscito! Puoi chiudere questa scheda e tornare all'agente."
               if ok else "Accesso non riuscito. Riprova.")
        self.wfile.write(("<html><body style='font-family:sans-serif;"
                          "text-align:center;margin-top:4em'><h2>%s</h2></body></html>"
                          % msg).encode("utf-8"))

    def log_message(self, *_a):
        pass  # silenzio


def build_authorize_url(challenge, state, redirect_uri=REDIRECT_URI):
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "scope": SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "id_token_add_organizations": "true",
        "codex_cli_simplified_flow": "true",
        "originator": ORIGINATOR,
    }
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)


def login(open_browser=True, timeout=300, on_url=None):
    """Esegue il login OAuth completo (da lanciare sul PC con browser).
    Avvia un server su localhost:1455, apre il browser, cattura il code,
    lo scambia per i token e li salva in codex-auth.json.
    `on_url(url)` viene chiamato con l'URL da aprire (per mostrarlo nella GUI).
    Ritorna il dict dei token salvati. Solleva eccezione in caso di errore.
    """
    verifier, challenge = make_pkce()
    state = secrets.token_hex(16)
    _CallbackHandler.result = {}

    server = None
    last_err = None
    for port in REDIRECT_PORTS:
        try:
            server = http.server.HTTPServer(("127.0.0.1", port), _CallbackHandler)
            redirect_uri = _redirect_uri(port)
            break
        except OSError as e:
            last_err = e
    if server is None:
        raise RuntimeError("Impossibile aprire una porta di callback %s (%s). "
                           "Libera la porta 1455 o 1457 e riprova."
                           % (list(REDIRECT_PORTS), last_err))
    server.timeout = 1

    url = build_authorize_url(challenge, state, redirect_uri)
    if on_url:
        try:
            on_url(url)
        except Exception:
            pass
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    deadline = time.time() + timeout
    try:
        while time.time() < deadline and not _CallbackHandler.result.get("code") \
                and not _CallbackHandler.result.get("error"):
            server.handle_request()
    finally:
        try:
            server.server_close()
        except Exception:
            pass

    res = _CallbackHandler.result
    if res.get("error"):
        raise RuntimeError("OAuth error: %s" % res["error"])
    code = res.get("code")
    if not code:
        raise RuntimeError("Login scaduto: nessun codice ricevuto.")
    if res.get("state") and res["state"] != state:
        raise RuntimeError("State non corrispondente (possibile attacco CSRF).")

    j = _post_form(TOKEN_URL, {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
    })
    tokens = _tokens_from_response(j)
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise RuntimeError("Risposta token incompleta dal server OAuth.")
    save_auth(tokens)
    return tokens


# ----------------------------------------------------------------------------
# Refresh / validita' token
# ----------------------------------------------------------------------------

def refresh(auth):
    """Rinnova l'access_token col refresh_token. Salva e ritorna il nuovo dict."""
    j = _post_form(TOKEN_URL, {
        "grant_type": "refresh_token",
        "refresh_token": auth["refresh_token"],
        "client_id": CLIENT_ID,
    })
    tokens = _tokens_from_response(j, prev=auth)
    if not tokens.get("access_token"):
        raise RuntimeError("Refresh fallito: nessun access_token nella risposta.")
    save_auth(tokens)
    return tokens


def fetch_models(auth=None):
    """Chiede al backend l'elenco dei modelli di QUESTO account e lo normalizza.

    Ritorna lista di dict: slug, display_name, description, priority,
    visibility, supported_efforts, default_effort, context_window.
    Solleva eccezione se la rete o il login non vanno.
    """
    auth = ensure_valid(auth)
    req = urllib.request.Request(MODELS_URL)
    req.add_header("Authorization", "Bearer %s" % auth["access_token"])
    if auth.get("account_id"):
        req.add_header("chatgpt-account-id", auth["account_id"])
    req.add_header("originator", ORIGINATOR)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json")
    with urllib.request.urlopen(req, context=_ctx(), timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = []
    for m in data.get("models") or []:
        slug = m.get("slug")
        if not slug:
            continue
        efforts = [e.get("effort") for e in (m.get("supported_reasoning_levels") or [])
                   if e.get("effort")]
        out.append({
            "slug": slug,
            "display_name": m.get("display_name") or slug,
            "description": m.get("description") or "",
            "priority": m.get("priority", 999),
            "visibility": m.get("visibility", "list"),
            "supported_efforts": efforts or list(EFFORT.values()),
            "default_effort": m.get("default_reasoning_level") or "medium",
            "context_window": m.get("context_window") or 0,
        })
    out.sort(key=lambda d: (d.get("priority", 999), d["slug"]))
    return out


def list_models(auth=None):
    """Compatibilita': solo gli slug, chiesti al backend."""
    return [m["slug"] for m in fetch_models(auth)]


def _load_models_cache():
    try:
        with open(MODELS_FILE, "r") as f:
            data = json.load(f)
        if isinstance(data.get("models"), list) and data["models"]:
            return data
    except Exception:
        pass
    return None


def _save_models_cache(models):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(MODELS_FILE, "w") as f:
            json.dump({"fetched": int(time.time()), "models": models}, f, indent=1)
    except Exception:
        pass


def get_models(refresh=False, max_age=MODELS_MAX_AGE):
    """Elenco dei modelli, senza niente cablato nel codice.

    Ordine di preferenza: cache recente -> backend -> cache vecchia ->
    FALLBACK_MODELS. Ritorna (models, origine) dove origine e' una stringa
    leggibile ('backend', 'cache di <data>', 'elenco incorporato').
    """
    cache = _load_models_cache()
    eta = (time.time() - cache.get("fetched", 0)) if cache else None
    if cache and not refresh and eta is not None and eta < max_age:
        return cache["models"], "cache (%s)" % _quando(cache.get("fetched"))
    if have_auth():
        try:
            models = fetch_models()
            if models:
                _save_models_cache(models)
                return models, "backend"
        except Exception as e:
            if cache:
                return cache["models"], "cache (%s; backend non raggiungibile: %s)" % (
                    _quando(cache.get("fetched")), str(e)[:60])
            return list(FALLBACK_MODELS), "elenco incorporato (backend non raggiungibile)"
    if cache:
        return cache["models"], "cache (%s)" % _quando(cache.get("fetched"))
    return list(FALLBACK_MODELS), "elenco incorporato (nessun login)"


def _quando(ts):
    if not ts:
        return "?"
    try:
        return time.strftime("%d/%m/%Y %H:%M", time.localtime(int(ts)))
    except Exception:
        return "?"


def visible_models(models=None):
    """Solo i modelli da mostrare nel menu (il backend nasconde gli alias)."""
    if models is None:
        models, _ = get_models()
    return [m for m in models if m.get("visibility", "list") == "list"]


def model_info(slug, models=None):
    """Metadati di un modello, o None se sconosciuto."""
    if models is None:
        models, _ = get_models()
    for m in models:
        if m.get("slug") == slug:
            return m
    return None


def effort_for(slug, thinking="Bilanciato", models=None):
    """Il reasoning.effort da mandare, verificato contro cio' che il modello
    dichiara di supportare. Se il livello chiesto non c'e', scende al piu'
    vicino disponibile invece di far fallire la chiamata."""
    voluto = EFFORT.get(thinking, "medium")
    info = model_info(slug, models)
    if not info:
        return voluto
    supportati = info.get("supported_efforts") or []
    if not supportati or voluto in supportati:
        return voluto
    # scendo (e se non c'e' niente sotto, salgo) lungo la scala degli effort
    try:
        i = EFFORT_SCALE.index(voluto)
    except ValueError:
        return info.get("default_effort", "medium")
    for j in range(i - 1, -1, -1):
        if EFFORT_SCALE[j] in supportati:
            return EFFORT_SCALE[j]
    for j in range(i + 1, len(EFFORT_SCALE)):
        if EFFORT_SCALE[j] in supportati:
            return EFFORT_SCALE[j]
    return info.get("default_effort", "medium")


def ensure_valid(auth=None):
    """Carica i token, li rinnova se stanno per scadere, e li ritorna.
    Solleva RuntimeError se non c'e' nessun login salvato."""
    auth = auth or load_auth()
    if not auth or not auth.get("refresh_token"):
        raise RuntimeError("Nessun login ChatGPT trovato. Esegui prima il login "
                           "sul PC e copia codex-auth.json in ~/.config/agente/.")
    if int(time.time()) >= int(auth.get("expires_at", 0)) - REFRESH_MARGIN:
        auth = refresh(auth)
    return auth


# ----------------------------------------------------------------------------
# Traduzione: formato Gemini (usato in tutta la GUI) <-> Responses API
# ----------------------------------------------------------------------------

def tools_to_responses(gemini_tools):
    """Converte i TOOLS in formato Gemini ([{functionDeclarations:[...]}]) nel
    formato Responses ([{type:function, name, description, parameters}]).
    I tool 'web_search'/'web_fetch' restano (verranno gestiti dalla GUI via
    chiamata Gemini ausiliaria, se disponibile)."""
    out = []
    for group in gemini_tools or []:
        for fd in group.get("functionDeclarations", []):
            out.append({
                "type": "function",
                "name": fd["name"],
                "description": fd.get("description", ""),
                "parameters": fd.get("parameters", {"type": "object", "properties": {}}),
            })
    return out


def _image_data_url(inline):
    mime = inline.get("mimeType", "image/png")
    return "data:%s;base64,%s" % (mime, inline.get("data", ""))


def contents_to_input(contents):
    """Traduce la storia in formato Gemini -> lista di item Responses 'input'.
    Gestisce: testo, immagini, functionCall/functionResponse, e il ragionamento
    cifrato conservato come part speciale {"_codex_reasoning": item}."""
    items = []
    for msg in contents:
        role = msg.get("role", "user")
        parts = msg.get("parts", []) or []
        if role == "user":
            # i functionResponse sono memorizzati in content role=user (come Gemini)
            fr_parts = [p for p in parts if "functionResponse" in p]
            other = [p for p in parts if "functionResponse" not in p]
            for p in fr_parts:
                fr = p["functionResponse"]
                resp = fr.get("response", {})
                items.append({
                    "type": "function_call_output",
                    "call_id": fr.get("id") or fr.get("name", ""),
                    "output": resp if isinstance(resp, str) else json.dumps(resp),
                })
            content = []
            for p in other:
                if "text" in p:
                    content.append({"type": "input_text", "text": p["text"]})
                elif "inlineData" in p:
                    content.append({"type": "input_image",
                                    "image_url": _image_data_url(p["inlineData"])})
            if content:
                items.append({"type": "message", "role": "user", "content": content})
        else:  # role == "model" / "assistant"
            for p in parts:
                if "_codex_reasoning" in p:
                    items.append(p["_codex_reasoning"])
                elif "functionCall" in p:
                    fc = p["functionCall"]
                    items.append({
                        "type": "function_call",
                        "name": fc.get("name", ""),
                        "arguments": json.dumps(fc.get("args", {}) or {}),
                        "call_id": fc.get("id") or fc.get("name", ""),
                    })
                elif "text" in p:
                    items.append({"type": "message", "role": "assistant",
                                  "content": [{"type": "output_text", "text": p["text"]}]})
    return items


def _output_items_to_parts(output):
    """Traduce gli item di output Responses -> parts in formato Gemini, da
    appendere a contents (cosi' il rendering esistente funziona invariato)."""
    parts = []
    for item in output:
        t = item.get("type")
        if t == "reasoning":
            # conserva l'item intero (encrypted_content) per i turni successivi
            parts.append({"_codex_reasoning": item})
            summ = item.get("summary") or []
            txt = "".join(s.get("text", "") for s in summ if isinstance(s, dict))
            if txt:
                parts.append({"text": txt})
        elif t == "message":
            txt = "".join(c.get("text", "") for c in item.get("content", [])
                          if c.get("type") in ("output_text", "text"))
            if txt:
                parts.append({"text": txt})
        elif t == "function_call":
            args = item.get("arguments", "{}")
            try:
                args = json.loads(args) if isinstance(args, str) else args
            except Exception:
                args = {}
            parts.append({"functionCall": {
                "name": item.get("name", ""),
                "args": args or {},
                "id": item.get("call_id") or item.get("id", ""),
            }})
    return parts


# ----------------------------------------------------------------------------
# Chiamata al modello (Responses API sul backend Codex, streaming SSE)
# ----------------------------------------------------------------------------

def call(contents, model, thinking="Bilanciato", system="", tools=None,
         cancel=None, on_text=None, cache_key=None, timeout=300):
    """Esegue UN turno. Ritorna, per restare compatibile con il loop _worker
    della GUI (che si aspetta lo stesso shape di Gemini):
        {"candidates": [{"content": {"role": "model", "parts": [...]}}]}
    oppure {"error": {"message": ...}}.

    on_text(delta) viene chiamato (se passato) per lo streaming del testo.
    cancel: threading.Event per interrompere. cache_key: id stabile per chat.
    """
    try:
        auth = ensure_valid()
    except Exception as e:
        return {"error": {"message": str(e)}}

    cache_key = cache_key or str(uuid.uuid4())
    slug = model or DEFAULT_MODEL
    body = {
        "model": slug,
        "instructions": system or "",
        "input": contents_to_input(contents),
        "tools": tools or [],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
        "reasoning": {"effort": effort_for(slug, thinking), "summary": "auto"},
        "store": False,
        "stream": True,
        "include": ["reasoning.encrypted_content"],
        "prompt_cache_key": cache_key,
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(RESPONSES_URL, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer %s" % auth["access_token"])
    if auth.get("account_id"):
        req.add_header("chatgpt-account-id", auth["account_id"])
    req.add_header("OpenAI-Beta", "responses=experimental")
    req.add_header("originator", ORIGINATOR)
    req.add_header("session_id", cache_key)
    req.add_header("conversation_id", cache_key)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "text/event-stream")

    try:
        resp = urllib.request.urlopen(req, context=_ctx(), timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(detail).get("error", {}).get("message", detail)
        except Exception:
            msg = detail
        if e.code == 401:
            msg = "Token non valido o scaduto (401). " + msg
        elif e.code == 403:
            msg = "Accesso negato (403): controlla account/abbonamento. " + msg
        elif e.code == 429:
            msg = "Limite di utilizzo raggiunto (429). " + msg
        elif e.code == 400 and "model" in msg.lower():
            # slug sbagliato o ritirato: dico subito quali sono quelli veri
            try:
                disponibili = ", ".join(m["slug"] for m in visible_models())
            except Exception:
                disponibili = ", ".join(MODELS)
            msg = ("il modello '%s' non e' accettato dal backend. Disponibili "
                   "ora: %s. (Impostazioni > Modello > Aggiorna elenco.) %s"
                   % (slug, disponibili, msg))
        return {"error": {"message": "HTTP %s: %s" % (e.code, msg[:600])}}
    except urllib.error.URLError as e:
        return {"error": {"message": "Rete: %s" % e.reason}}

    output_items = {}   # id -> item completo (da output_item.done)
    order = []          # ordine di completamento
    final_output = None
    modello_reale = None    # quello che il backend dice di aver usato davvero
    usage = None
    try:
        for raw in resp:
            if cancel is not None and cancel.is_set():
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                evt = json.loads(payload)
            except Exception:
                continue
            etype = evt.get("type", "")
            # il backend riporta il modello davvero usato: lo teniamo per
            # mostrarlo (puo' differire dallo slug chiesto, es. alias/routing)
            r_obj = evt.get("response")
            if isinstance(r_obj, dict):
                if r_obj.get("model"):
                    modello_reale = r_obj["model"]
                if r_obj.get("usage"):
                    usage = r_obj["usage"]
            if etype == "response.output_text.delta":
                if on_text:
                    try:
                        on_text(evt.get("delta", ""))
                    except Exception:
                        pass
            elif etype == "response.output_item.done":
                item = evt.get("item") or {}
                iid = item.get("id") or ("item_%d" % len(order))
                if iid not in output_items:
                    order.append(iid)
                output_items[iid] = item
            elif etype == "response.completed":
                final_output = (evt.get("response") or {}).get("output")
            elif etype in ("response.failed", "error"):
                err = (evt.get("response") or evt).get("error") or {}
                return {"error": {"message": err.get("message", "errore stream")}}
    except Exception as e:
        return {"error": {"message": "Stream interrotto: %s" % e}}
    finally:
        try:
            resp.close()
        except Exception:
            pass

    # Gli item completi arrivano via 'response.output_item.done'. Su alcuni
    # backend 'response.completed' ha output=[] (vuoto): usiamo quindi gli item
    # raccolti, e ricorriamo a final_output solo se non ne abbiamo nessuno.
    if order:
        items = [output_items[i] for i in order]
    elif final_output:
        items = final_output
    else:
        items = []
    parts = _output_items_to_parts(items)
    if not parts:
        parts = [{"text": ""}]
    out = {"candidates": [{"content": {"role": "model", "parts": parts}}],
           "modelVersion": modello_reale or slug,      # stesso campo di Gemini
           "requestedModel": slug}
    if usage:
        out["usageMetadata"] = usage
    return out


# ----------------------------------------------------------------------------
# CLI: login da terminale (sul PC principale)
# ----------------------------------------------------------------------------

def _cli():
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "login"
    if cmd == "login":
        print("Apro il browser per il login a ChatGPT (OpenAI)...")
        print("Se non si apre, apri manualmente l'URL che compare qui sotto.\n")
        try:
            tokens = login(on_url=lambda u: print(u + "\n"))
        except Exception as e:
            print("ERRORE: %s" % e)
            sys.exit(1)
        print("\nLogin riuscito! Token salvati in:\n  %s" % AUTH_FILE)
        print("account_id: %s" % tokens.get("account_id"))
        print("\nOra copia questo file sul netbook in ~/.config/agente/")
    elif cmd == "status":
        a = load_auth()
        if not a:
            print("Nessun login salvato (%s assente)." % AUTH_FILE)
            sys.exit(1)
        left = int(a.get("expires_at", 0)) - int(time.time())
        print("Login presente. account_id=%s, access_token scade tra %d s%s"
              % (a.get("account_id"), left, " (SCADUTO)" if left < 0 else ""))
    elif cmd == "models":
        # 'models' usa la cache se recente, 'models --aggiorna' forza il backend
        forza = any(a in ("--aggiorna", "--refresh", "-r") for a in sys.argv[2:])
        modelli, origine = get_models(refresh=forza)
        print("Origine elenco: %s" % origine)
        for m in modelli:
            nascosto = "" if m.get("visibility") == "list" else "   [nascosto]"
            print("  %-18s %-18s %s%s" % (m["slug"], m.get("display_name", ""),
                                          m.get("description", ""), nascosto))
            print("  %18s ragionamento: %s (default %s), contesto %s token"
                  % ("", "/".join(m.get("supported_efforts") or []),
                     m.get("default_effort"), m.get("context_window") or "?"))
        print("\nCache: %s" % MODELS_FILE)
    elif cmd == "refresh":
        try:
            a = refresh(load_auth())
            print("Refresh ok. Scade tra %d s." % (int(a["expires_at"]) - int(time.time())))
        except Exception as e:
            print("ERRORE refresh: %s" % e)
            sys.exit(1)
    else:
        print("Uso: python3 provider_chatgpt.py [login|status|refresh|models]")


if __name__ == "__main__":
    _cli()
