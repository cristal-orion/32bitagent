# STUDIO — Usare l'abbonamento ChatGPT (Plus/Pro) via OAuth Codex

> ✅ **IMPLEMENTATO** (giugno 2026) in `provider_chatgpt.py` + integrazione in
> `agente_gui.py`. Login scelto: **browser sul PC + copia token** (no QR/device).
> Porta callback 1455 con fallback 1457. Test: `_test_provider.py`.
> ✅ **Testato dal vivo** contro un account ChatGPT reale: login, testo,
> function calling e loop a 2 turni funzionano. NB: i nomi modello sono
> cambiati — usare `gpt-5.5`/`gpt-5.4`/`gpt-5.4-mini` (non `gpt-5-codex`);
> l'elenco si chiede a `.../codex/models?client_version=0.0.0` (`list_models()`).


> Documento di studio per integrare in `agente_gui.py` un secondo "provider" che
> usa l'**abbonamento ChatGPT** invece dell'API a consumo, con lo stesso
> meccanismo di Codex CLI / opencode / pi / Hermes.
> Salvato per riprendere dopo un `/clear`. Data: giugno 2026.

---

## 0. Nota onesta (ToS)
Gli endpoint `chatgpt.com/backend-api/codex/responses` sono **API private non
documentate** di OpenAI: il client "previsto" è Codex. Usarle da un client
custom è **zona grigia rispetto ai ToS**, anche col proprio abbonamento. Vale per
noi come per opencode/pi: tutti questi progetti dichiarano "**solo uso personale,
non commerciale, non multi-utente, non rivendita**". Procediamo con questa
consapevolezza. Rischi pratici: account flag (basso per uso personale leggero),
e gli endpoint possono cambiare senza preavviso (fragilità).

---

## 1. Architettura in 3 parti
1. **Login** → ottenere `access_token` + `refresh_token` + `account_id`.
2. **Gestione token** → salvarli e rinnovarli quando scadono.
3. **Chiamata al modello** → POST al backend Codex in formato "Responses API",
   leggendo lo stream SSE.

---

## 2. LOGIN (OAuth PKCE)

**Client pubblico Codex (non è un segreto):**
```
client_id = app_EMoamEEZ73f0CkXaXp7hrann
```

**Endpoint:**
```
authorize : https://auth.openai.com/oauth/authorize
token     : https://auth.openai.com/oauth/token
```
**Parametri authorize (flusso browser, PKCE S256):**
```
response_type=code
client_id=app_EMoamEEZ73f0CkXaXp7hrann
redirect_uri=http://localhost:1455/auth/callback
scope=openid profile email offline_access
code_challenge=<S256(code_verifier)>
code_challenge_method=S256
state=<random>
# Codex aggiunge anche flag tipo: id_token_add_organizations=true , codex_cli_simplified_flow=true
```
Il browser apre l'URL, l'utente fa login, redirect a
`http://localhost:1455/auth/callback?code=...&state=...`. Il client cattura il
`code` (mini server HTTP locale su porta 1455).

**Scambio code → token:**
```
POST https://auth.openai.com/oauth/token   (application/x-www-form-urlencoded)
grant_type=authorization_code
code=<code>
redirect_uri=http://localhost:1455/auth/callback
client_id=app_EMoamEEZ73f0CkXaXp7hrann
code_verifier=<verifier>
→ { access_token, refresh_token, id_token, expires_in }
```

### 2b. Flusso DEVICE CODE (headless, ideale per il cucciolo senza browser)
```
POST https://auth.openai.com/api/accounts/deviceauth/usercode
  body JSON: {"client_id":"app_EMoamEEZ73f0CkXaXp7hrann"}
  → { device auth id, user_code, verification URL, interval }
Poll: POST https://auth.openai.com/api/accounts/deviceauth/token
  body: device auth id + user code
  403/404 = in attesa; continua a fare poll ogni ~5s (timeout ~15min)
  → al termine restituisce i token (o un code da scambiare su /oauth/token)
```
> Il device-flow è meno documentato del browser. **Strada più affidabile per il
> netbook:** fare il login sul PC principale (browser) e **copiare i token** sul
> cucciolo, che poi li rinnova da solo col refresh_token (niente browser lì).

---

## 3. GESTIONE TOKEN

**Estrarre `account_id`** dal JWT (decodifica base64url del payload, senza
verifica firma): claim
```
payload["https://api.openai.com/auth"]["chatgpt_account_id"]
```
(usare `access_token` o `id_token`). È l'ID che va nell'header `ChatGPT-Account-Id`.

**Refresh** (quando l'access_token sta per scadere, margine ~5 min):
```
POST https://auth.openai.com/oauth/token   (form-urlencoded)
grant_type=refresh_token
refresh_token=<refresh>
client_id=app_EMoamEEZ73f0CkXaXp7hrann
scope=openid profile email offline_access
→ nuovo access_token (a volte anche nuovo refresh_token)
```

**Storage** (es. `~/.config/agente/codex-auth.json`), simile a `~/.codex/auth.json`:
```json
{
  "access_token": "...",
  "refresh_token": "...",
  "account_id": "...",
  "id_token": "...",
  "expires_at": 0
}
```

---

## 4. CHIAMATA AL MODELLO (Responses API sul backend Codex)

**URL:**
```
POST https://chatgpt.com/backend-api/codex/responses
```

**Header (ESATTI — un originator sbagliato dà 403):**
```
Authorization: Bearer <access_token>
ChatGPT-Account-Id: <account_id>          # PascalCase!
OpenAI-Beta: responses=experimental       # per SSE (websocket usa un altro valore)
originator: codex_cli_rs                   # whitelist: codex_cli_rs | codex_vscode | codex_sdk_ts | "Codex*"
User-Agent: codex_cli_rs/0.0.1 (Linux ...)
session_id: <uuid per conversazione>       # (alcune fonti: header cache-affinity "session-id" trattino)
Accept: text/event-stream
Content-Type: application/json
```

**Body (formato Responses API):**
```json
{
  "model": "gpt-5-codex",
  "instructions": "<system prompt in stile Codex>",
  "input": [ { "type":"message", "role":"user",
               "content":[ {"type":"input_text","text":"..."} ] } ],
  "tools": [ {"type":"function","name":"...","description":"...","parameters":{...}} ],
  "tool_choice": "auto",
  "parallel_tool_calls": true,
  "reasoning": { "effort": "medium", "summary": "auto" },
  "text": { "verbosity": "medium" },
  "store": false,
  "stream": true,
  "include": ["reasoning.encrypted_content"],
  "prompt_cache_key": "<uuid conversazione>"
}
```
Note importanti:
- Contenuto testo = `input_text`; immagini = `input_image` (con data URL base64) →
  **lo screenshot/incolla continua a funzionare**.
- `store:false` ⇒ **conversazione stateless**: a ogni turno mandi TUTTA la storia,
  e **rimandi indietro gli item `reasoning.encrypted_content`** che il modello
  ti ha restituito (così mantiene il ragionamento senza che il server lo salvi).
- `reasoning.effort` ↔ il nostro selettore "Ragionamento" (Veloce/Bilanciato/Profondo
  → low/medium/high). Già pronto!

**Risposta = stream SSE** (`Accept: text/event-stream`): righe `data: {json}`.
Eventi principali da gestire:
- `response.output_text.delta` → pezzi di testo
- `response.function_call_arguments.delta` / `.done` → tool call
- `response.output_item.done` → item completati (incl. `reasoning` con encrypted_content da conservare)
- `response.completed` → fine

**Modelli disponibili sull'abbonamento:** `gpt-5-codex` (default Codex), `gpt-5`,
e varianti mini. Dipende dal piano (Plus/Pro). Rate limit legati al piano.

---

## 5. COSA CAMBIA RISPETTO AL NOSTRO CODICE (Gemini)
Oggi `agente_gui.py` usa Gemini: `generateContent`, `functionDeclarations`,
`inlineData` per immagini, risposta NON-streaming. Per Codex serve:
- formato **Responses API** (diverso da Gemini);
- **tool** in formato Responses (`type:function`);
- **immagini** come `input_image` (data URL) invece di `inlineData`;
- **parsing SSE streaming** (oggi facciamo non-stream);
- gestione `reasoning.encrypted_content` per il multi-turn stateless.
➡️ Conviene farlo come **provider separato** (`provider: "gemini" | "chatgpt"` nelle
impostazioni), tenendo intatto il client Gemini. Pure-Python stdlib: fattibile
(urllib per HTTP+SSE, json, base64 per il JWT). Niente Node.

---

## 6. STRATEGIA CONSIGLIATA PER IL CUCCIOLO
- **Login sul PC principale** (browser PKCE su localhost:1455) → ottieni i token.
- Copia `codex-auth.json` sul netbook in `~/.config/agente/`.
- Il netbook **rinnova da solo** l'access_token col refresh_token (nessun browser lì).
- In alternativa: device-code flow direttamente sul netbook (più fragile).
> Tutto il "peso" resta una semplice chiamata HTTPS: gira benissimo a 32 bit.

---

## 7. IMPLEMENTAZIONI DI RIFERIMENTO (da studiare/copiare)
- `numman-ali/opencode-openai-codex-auth` — plugin opencode (flusso a 7 step, refresh, headers).
- `badlogic/pi-mono` issue #1828 + file `openai-codex-responses.ts` — fix header (originator/UA/account-id) che risolve i 403. **Fonte migliore per gli header esatti.**
- `cykonova/...`, `ndycode/oc-codex-multi-auth` — varianti opencode (multi-account, refresh).
- `tumf/opencode-openai-device-auth` — flusso DEVICE CODE in TS (endpoint deviceauth).
- `7shi/codex-oauth`, `EvanZhouDev/openai-oauth` — sample OAuth + uso del token.
- `openai/codex` (codex-rs) — sorgente ufficiale: costruzione richiesta, originator, headers.

## 8. PROSSIMI PASSI (quando riprendiamo)
1. Decidere: device-code sul netbook OPPURE login-sul-PC + copia token. (consiglio: la seconda)
2. Scrivere modulo `provider_chatgpt` (login + refresh + call SSE) pure-stdlib.
3. Verificare gli header esatti contro `pi-mono/openai-codex-responses.ts` (leggere il file raw).
4. Aggiungere nelle Impostazioni la scelta provider (Gemini / ChatGPT).
5. Mappare: tool, immagini (input_image), reasoning.effort dal selettore esistente.
6. Test: prima un singolo turno testo, poi tool, poi immagine, poi multi-turn (encrypted reasoning).
