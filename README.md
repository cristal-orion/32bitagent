# 32bitagent

Un agente AI di coding **leggero**, pensato per macchine vecchie e a **32 bit**
(es. Acer con Intel Atom + 2 GB di RAM, Q4OS), dove `node`/`bun`/`npm` non girano.

Tutto il lavoro pesante è sui server di Google (**API Gemini**); in locale gira
solo un client in **Python puro (sola libreria standard)**, senza `pip install`
di dipendenze native. Footprint minimo: ideale per un Atom/2 GB.

## Caratteristiche
- 🪟 GUI leggera in **Tkinter** in stile chat: sidebar dello storico (a scomparsa),
  bolle dei messaggi, temi viola/scuro/chiaro, font regolabile.
- 💾 **Memoria delle chat** persistente su disco (le ritrovi dopo il riavvio).
- 📎 **Incolla screenshot** con `Ctrl+V` (mostrato a video) e allega file immagine.
- 🔧 Tool: `read_file`, `write_file`, `list_dir`, `run_bash` (con conferma da tastiera).
- 🌐 **Web**: `web_search` e `web_fetch` (ricerca e lettura di pagine via Gemini).
- 🧠 **Personalità** (`soul.md`) e **memoria a lungo termine** (`memory.md`)
  editabili; l'agente può aggiornare la memoria da solo e proporre modifiche al
  proprio carattere (con conferma).
- 🎚️ Selettore del **livello di ragionamento** (thinking budget di Gemini / `reasoning.effort` di Codex).
- 🔁 **Due provider** a scelta: **Gemini** (chiave API a consumo) oppure il tuo
  **abbonamento ChatGPT** (Plus/Pro) via OAuth Codex — vedi sotto.
- ⌨️ Conferma comandi e stop generazione **da tastiera** (Invio / N / Esc).
- 🖥️ Versione **da terminale** di fallback (`agente.py`) se Tkinter non è disponibile.

## Provider ChatGPT (abbonamento, via Codex)
In alternativa alla chiave Gemini puoi usare il tuo **abbonamento ChatGPT**
(lo stesso meccanismo di Codex CLI / opencode). Strategia consigliata per il
netbook: **login sul PC principale + copia del file token**.

```bash
# sul PC principale (con browser):
python3 provider_chatgpt.py login      # apre il browser, fai login OpenAI
python3 provider_chatgpt.py status     # verifica i token salvati
# poi copia ~/.config/agente/codex-auth.json sul netbook in ~/.config/agente/
```

Il netbook **rinnova da solo** l'access_token col refresh_token (niente browser
lì). Dalla GUI: *Impostazioni → Provider → ChatGPT*. La porta di callback è 1455
con fallback automatico a 1457 (utile se 1455 è occupata, es. da browseros).

> Nota ToS: gli endpoint `chatgpt.com/backend-api/codex/*` sono API private di
> OpenAI — uso personale, non commerciale; possono cambiare senza preavviso.

## Requisiti
- Python 3.7+
- `python3-tk` (GUI) e `xclip` (per incollare gli screenshot dalla clipboard):

  ```bash
  sudo apt install python3-tk xclip
  ```
- Una **chiave API Gemini**: https://aistudio.google.com/apikey

## Installazione e avvio

```bash
git clone https://github.com/cristal-orion/32bitagent.git
cd 32bitagent
python3 agente_gui.py
```

Al primo avvio incolla la chiave Gemini nella finestrella. In alternativa:

```bash
export GEMINI_API_KEY="la_tua_chiave"
# oppure, persistente:
mkdir -p ~/.config/agente && echo 'la_tua_chiave' > ~/.config/agente/api_key
```

Versione da terminale (se Tkinter non c'è):

```bash
python3 agente.py
```

## File del progetto
| File | Cos'è |
|---|---|
| `agente_gui.py` | Interfaccia grafica (versione principale) |
| `provider_chatgpt.py` | Provider abbonamento ChatGPT (OAuth Codex), pure stdlib |
| `agente.py` / `agente_semplice.py` | Versione da terminale (fallback) |
| `_test_gui.py` | Test headless GUI (`xvfb-run -a python3 _test_gui.py`) |
| `_test_provider.py` | Test headless del provider ChatGPT (`python3 _test_provider.py`) |
| `prompt-tema-q4os.txt` | Prompt di esempio per generare temi colore Q4OS/TDE |

## Dove sono i dati
Tutto in `~/.config/agente/`: chiave API, chat (`chats/`), impostazioni,
`soul.md` (personalità) e `memory.md` (memoria). Per un backup, copia quella cartella.

## Licenza
MIT.
