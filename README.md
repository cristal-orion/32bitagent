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
- 🔧 **24 strumenti** per usare il PC per davvero (vedi tabella sotto): modifica
  chirurgica dei file, grep, comandi in background, screenshot che l'agente
  *vede*, stato del sistema, processi, apt, appunti, notifiche.
- ✅ I comandi in **sola lettura** (`ls`, `cat`, `grep`, `git status/diff/log`,
  `ps`, `df`…) partono senza chiedere niente; tutto ciò che scrive o installa
  chiede **conferma da tastiera**. L'allowlist si disattiva dal menu.
- 🌐 **Web**: `web_search` e `web_fetch` (ricerca e lettura di pagine via Gemini).
- 🧠 **Personalità** (`soul.md`) e **memoria a lungo termine** (`memory.md`)
  editabili; l'agente può aggiornare la memoria da solo e proporre modifiche al
  proprio carattere (con conferma).
- 🎚️ Selettore del **livello di ragionamento** (thinking budget di Gemini /
  `reasoning.effort` di Codex, adattato a quelli che il modello supporta).
- 🔁 **Due provider** a scelta: **Gemini** (chiave API a consumo) oppure il tuo
  **abbonamento ChatGPT** (Plus/Pro) via OAuth Codex — vedi sotto.
- 🏷️ **Elenco modelli non cablato**: quello di ChatGPT si chiede al backend
  (con cache), e puoi sempre **scrivere a mano il codice** di un modello nuovo.
  L'header mostra il modello che il backend dice di aver usato *davvero*.
- ⌨️ Conferma comandi e stop generazione **da tastiera** (Invio / N / Esc).
- 🖱️ Scorrimento con **rotella e due dita sul touchpad**, PageUp/PageDown e
  Ctrl+Home/Fine.
- 🖥️ Versione **da terminale** di fallback (`agente.py`) se Tkinter non è disponibile.

## Cosa sa fare l'agente (strumenti)

Dalla GUI: *Aiuto → Cosa sa fare l'agente*. In `strumenti.py`, solo stdlib.

| Strumento | Cosa fa | Conferma |
|---|---|---|
| `read_file` | legge un file, anche solo un intervallo di righe numerate | no |
| `write_file` | crea o sovrascrive un file intero | sì |
| `edit_file` | **sostituisce solo il pezzo che cambia** (niente riscritture) | sì |
| `list_dir` / `tree` | contenuto di una cartella / albero del progetto | no |
| `search_text` | grep ricorsivo con regex, salta `.git` e `__pycache__` | no |
| `find_files` | cerca file per nome (`*.kcsrc`, `*.py`…) | no |
| `run_bash` | comando shell, con `timeout`, `cwd` e `background` | solo se scrive |
| `job` | segue i comandi in background: stato, log, kill | solo kill |
| `python_run` | esegue un frammento Python (calcoli, colori, conversioni) | sì |
| `git` | `status`/`diff`/`log` liberi, `add`/`commit`/`push` con conferma | solo se scrive |
| `system_info` | distro, CPU, RAM, swap, dischi, carico, batteria, temperature, schermo | no |
| `process` | processi ordinati per RAM occupata; termina quelli bloccati | solo kill |
| `screenshot` | cattura lo schermo e **la fa vedere al modello** | sì |
| `open_path` | apre file, cartelle o URL con l'app predefinita | sì |
| `clipboard` | legge e scrive gli appunti di sistema | sì |
| `notify` | notifica sul desktop (utile a fine lavoro lungo) | no |
| `install_package` | `apt install` in background (via `pkexec`), o solo verifica | sì |
| `change_dir` | cambia la cartella di lavoro | no |
| `remember` / `update_memory` / `update_personality` | memoria e carattere | solo il carattere |

**Cartella di lavoro**: *Impostazioni → Cartella di lavoro…* (o `change_dir`).
Da lì partono i percorsi relativi e i comandi; è mostrata nell'header.

**Lavori lunghi**: sull'Atom `apt`, le compilazioni e i download sforano
qualunque timeout. L'agente li lancia con `background=true`, li segue col tool
`job` leggendo il log e ti avvisa con `notify` quando finiscono. I log stanno in
`~/.cache/agente/jobs/`.

**Screenshot**: serve un programma di cattura. Se manca, l'agente te lo dice e
propone di installarlo:

```bash
sudo apt install scrot            # oppure: imagemagick, per 'import'
```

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

## Modelli: elenco sempre aggiornato, niente codici cablati

I nomi dei modelli cambiano spesso (ieri `gpt-5.5`, oggi `gpt-5.6-sol` /
`-terra` / `-luna`). Perciò l'elenco **non è scritto nel codice**:

- viene **chiesto al backend** di ChatGPT e salvato in
  `~/.config/agente/codex-models.json`, con nome, descrizione, livelli di
  ragionamento supportati e finestra di contesto;
- si aggiorna da sé una volta al giorno, o subito con *Impostazioni → Modello e
  provider → Aggiorna elenco modelli ChatGPT*;
- dal terminale: `python3 provider_chatgpt.py models --aggiorna`;
- se esce un modello che il programma ancora non conosce, usa
  *→ + altro modello (scrivi il codice)…*: resta salvato nell'elenco. Vale anche
  per Gemini, che non ha un endpoint di listing usabile.

Se un codice non è più accettato, l'errore dice quali sono quelli validi adesso.
Il livello di ragionamento (Veloce/Bilanciato/Profondo) viene tradotto
nell'effort supportato da *quel* modello, scendendo al più vicino invece di far
fallire la chiamata.

**Quale modello sto usando?** *Impostazioni → Modello e provider → Modello in
uso: dettagli…* mostra il modello impostato, quello che il backend ha
**riportato** (campo `modelVersion`, la verità), l'effort inviato e da dove
viene l'elenco. Lo stesso dato entra nel prompt di sistema a ogni chiamata, così
l'agente non tira a indovinare quando gli chiedi chi è; se differisce,
l'header lo mostra come `impostato → reale`.

## Requisiti
- Python 3.7+
- `python3-tk` (GUI) e `xclip` (appunti e incolla degli screenshot):

  ```bash
  sudo apt install python3-tk xclip
  ```
- Opzionali, ognuno abilita uno strumento: `scrot` (o `imagemagick`) per far
  vedere lo schermo all'agente, `libnotify-bin` per le notifiche, `xdg-utils`
  per aprire file, `policykit-1` per `apt install` con la finestra della password:

  ```bash
  sudo apt install scrot libnotify-bin xdg-utils policykit-1
  ```

  Per sapere cosa hai già e cosa manca: `python3 strumenti.py`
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

Versione da terminale (se Tkinter non c'è) — usa gli stessi 24 strumenti:

```bash
python3 agente.py
# comandi della REPL: /reset  /cd <cartella>  /strumenti  /info  /lavori
#                     /conferme  /exit
```

## File del progetto
| File | Cos'è |
|---|---|
| `agente_gui.py` | Interfaccia grafica (versione principale) |
| `strumenti.py` | Gli strumenti dell'agente (file, ricerca, sistema, background) |
| `provider_chatgpt.py` | Provider abbonamento ChatGPT (OAuth Codex), pure stdlib |
| `agente.py` / `agente_semplice.py` | Versione da terminale (fallback) |
| `_test_gui.py` | Test headless GUI (`xvfb-run -a python3 _test_gui.py`) |
| `_test_strumenti.py` | Test degli strumenti (`python3 _test_strumenti.py`) |
| `_test_provider.py` | Test headless del provider ChatGPT (`python3 _test_provider.py`) |
| `prompt-tema-q4os.txt` | Prompt di esempio per generare temi colore Q4OS/TDE |

## Leggere e scorrere la chat
La conversazione si scorre con la **rotella del mouse** e con **due dita sul
touchpad**, con la barra a destra, e da tastiera con **PageUp/PageDown** e
**Ctrl+Home / Ctrl+Fine** (funzionano anche mentre stai scrivendo). Se il
puntatore è su un bordo o sulla barra di stato, la rotella muove comunque la
conversazione. Il testo troppo piccolo si ingrandisce con *Impostazioni → Font +*.

## Dove sono i dati
Tutto in `~/.config/agente/`: chiave API, chat (`chats/`), impostazioni,
`soul.md` (personalità), `memory.md` (memoria) e `codex-models.json` (cache
dell'elenco modelli). I log dei lavori in background stanno in
`~/.cache/agente/jobs/`. Per un backup, copia `~/.config/agente/`.

## Licenza
MIT.
