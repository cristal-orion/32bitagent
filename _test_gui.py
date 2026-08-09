#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco di prova headless per agente_gui.py (da eseguire sotto xvfb-run).
Non usa la rete: monkeypatcha call_gemini. Stampa OK o le traceback."""

import os
import time
import base64
import traceback

# isola la config in una home temporanea (prima dell'import del modulo!)
os.environ["HOME"] = "/tmp/agente_test_home"
os.makedirs(os.environ["HOME"], exist_ok=True)
os.environ["GEMINI_API_KEY"] = "dummy-key"

import agente_gui as A          # noqa: E402
import tkinter as tk            # noqa: E402

# in headless i messagebox modali bloccherebbero: li rendo no-op
A.messagebox.showerror = lambda *a, **k: None
A.messagebox.showinfo = lambda *a, **k: None
A.messagebox.showwarning = lambda *a, **k: None
A.messagebox.askyesno = lambda *a, **k: False

# rete simulata: NEXT contiene le risposte scriptate, poi si chiude con testo
STEP = {"n": 0}
NEXT = []
SYSTEMS = []
def fake_call(api_key, contents, model, thinking="Bilanciato", system=None):
    STEP["n"] += 1
    SYSTEMS.append(system or "")
    if NEXT:
        return NEXT.pop(0)
    if STEP["n"] == 1:
        return {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "list_dir", "args": {"path": "."}}}]}}]}
    return {"candidates": [{"content": {"role": "model", "parts": [
        {"text": "Ecco i file della cartella. Risposta di test completata."}]}}]}
A.call_gemini = fake_call

PNG1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def pump(root, n=15):
    for _ in range(n):
        root.update_idletasks()
        root.update()


def main():
    root = tk.Tk()
    app = A.App(root, "dummy-key")
    app.auto_approve = True            # evita la finestra modale di conferma
    pump(root)
    print("[ok] UI creata, Tk", tk.TkVersion)

    app.new_chat(); pump(root)
    print("[ok] nuova chat - chat totali:", len(app.chats))

    app._add_pending("image/png", PNG1x1); pump(root)
    assert len(app.pending_images) == 1
    print("[ok] allegato immagine - pending:", len(app.pending_images))

    app.input.insert("1.0", "elenca i file")
    app.send()
    for _ in range(80):
        pump(root, 5)
        time.sleep(0.05)
        if not app.busy:
            break
    assert not app.busy, "il turno non si e' concluso"
    n_parts = sum(len(c.get("parts", [])) for c in app.current["contents"])
    print("[ok] turno completato - contents:", len(app.current["contents"]),
          "parti:", n_parts)

    app.current["contents"].append({"role": "user", "parts": [
        {"inlineData": {"mimeType": "image/png",
                        "data": base64.b64encode(PNG1x1).decode()}}]})
    app.render_conversation(); pump(root)
    print("[ok] rendering immagine nella conversazione")

    app.theme_var.set("chiaro"); app._on_theme_change(); pump(root)
    app.theme_var.set("scuro"); app._on_theme_change(); pump(root)
    app._change_font(1); app._change_font(-1); pump(root)
    print("[ok] cambio tema e font")

    app.model_var.set("gemini-2.5-flash-lite"); app._on_model_change(); pump(root)
    print("[ok] cambio modello:", app.settings["model"])

    # --- provider ChatGPT (Codex) con call simulata ------------------------
    if A.provider_chatgpt is not None:
        CSTEP = {"n": 0}
        def fake_codex(contents, model, thinking="Bilanciato", system="",
                       tools=None, cancel=None, on_text=None, cache_key=None,
                       timeout=300):
            CSTEP["n"] += 1
            if CSTEP["n"] == 1:
                return {"candidates": [{"content": {"role": "model", "parts": [
                    {"_codex_reasoning": {"type": "reasoning", "id": "r1",
                                          "encrypted_content": "ENC"}},
                    {"functionCall": {"name": "list_dir", "args": {"path": "."},
                                      "id": "call_1"}}]}}]}
            return {"candidates": [{"content": {"role": "model", "parts": [
                {"text": "Risposta via ChatGPT/Codex (simulata)."}]}}]}
        A.provider_chatgpt.call = fake_codex
        A.provider_chatgpt.have_auth = lambda: True

        # selezione tramite il picker unificato (come fa il menu reale)
        app.model_pick.set("chatgpt::gpt-5.5"); app._on_model_pick(); pump(root)
        assert app.settings["provider"] == "chatgpt", app.settings["provider"]
        assert app.settings["codex_model"] == "gpt-5.5"
        assert app._active_model() == "gpt-5.5"
        print("[ok] picker -> provider ChatGPT attivo, modello:", app._active_model())

        # con token assente il picker deve RIFIUTARE e restare su gemini
        _saved = A.provider_chatgpt.have_auth
        A.provider_chatgpt.have_auth = lambda: False
        app.model_pick.set("gemini::gemini-2.5-flash"); app._on_model_pick()
        app.model_pick.set("chatgpt::gpt-5.4"); app._on_model_pick(); pump(root)
        assert app.settings["provider"] == "gemini", "doveva restare gemini senza token"
        print("[ok] picker rifiuta ChatGPT senza token (resta Gemini)")
        A.provider_chatgpt.have_auth = _saved
        app.model_pick.set("chatgpt::gpt-5.5"); app._on_model_pick(); pump(root)

        app.new_chat(); pump(root)
        app.input.insert("1.0", "elenca i file via codex")
        app.send()
        for _ in range(80):
            pump(root, 5)
            time.sleep(0.05)
            if not app.busy:
                break
        assert not app.busy, "il turno ChatGPT non si e' concluso"
        # verifica che il reasoning cifrato sia stato conservato fra le parti
        has_reason = any("_codex_reasoning" in p
                         for c in app.current["contents"] for p in c.get("parts", []))
        assert has_reason, "reasoning cifrato non conservato"
        texts = [p["text"] for c in app.current["contents"]
                 for p in c.get("parts", []) if "text" in p]
        assert any("Codex" in t for t in texts), "manca la risposta finale Codex"
        print("[ok] turno ChatGPT completato (tool + reasoning + testo)")

        app.model_pick.set("gemini::gemini-2.5-flash"); app._on_model_pick(); pump(root)
        assert app.settings["provider"] == "gemini"
        print("[ok] ritorno a Gemini")

    assert app._confirm("test") is True
    print("[ok] conferma tool (auto-approve)")

    # --- nuovi strumenti: registro, workdir, allowlist ----------------------
    decl = A.TOOLS[0]["functionDeclarations"]
    nomi = {d["name"] for d in decl}
    for atteso in ("edit_file", "search_text", "find_files", "tree", "job",
                   "system_info", "screenshot", "process", "install_package",
                   "clipboard", "notify", "open_path", "change_dir", "git",
                   "python_run", "web_search", "remember"):
        assert atteso in nomi, "manca la dichiarazione di " + atteso
    # web_search/web_fetch li serve direttamente _worker (chiamata Gemini ausiliaria)
    assert nomi - {"web_search", "web_fetch"} == set(A.TOOL_IMPL), \
        nomi ^ set(A.TOOL_IMPL)
    print("[ok] %d strumenti dichiarati e implementati" % len(decl))

    lavoro = os.path.join(os.environ["HOME"], "cartella-di-lavoro")
    os.makedirs(lavoro, exist_ok=True)
    assert app._set_workdir(lavoro) == lavoro
    assert A.strumenti.get_workdir() == lavoro
    assert A.load_settings()["workdir"] == lavoro
    assert "cartella-di-lavoro" in app.header_sub.cget("text")
    print("[ok] cartella di lavoro impostata e mostrata nell'header")

    app.auto_safe_var.set(False); app._on_auto_safe_change(); pump(root)
    assert A.strumenti.get_auto_safe() is False
    app.auto_safe_var.set(True); app._on_auto_safe_change(); pump(root)
    assert A.strumenti.get_auto_safe() is True
    print("[ok] interruttore conferme sola-lettura")

    # --- un tool che restituisce un'immagine (screenshot) la fa vedere ------
    PNG2x3 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAYAAABS3WWCAAAAFUlEQVR4nGP8z8DAwMDAxAADEA"
        "YAKlkCB4Uv1kEAAAAASUVORK5CYII=")
    A.strumenti._capture_screen = lambda tmp_png, delay: (
        open(tmp_png, "wb").write(PNG2x3), "finto")[1]
    NEXT[:] = [
        {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "screenshot", "args": {"reason": "test"}}}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [
            {"text": "Vedo lo schermo: sfondo scuro."}]}}]},
    ]
    app.new_chat(); pump(root)
    app.input.insert("1.0", "guarda lo schermo")
    app.send()
    for _ in range(120):
        pump(root, 5)
        time.sleep(0.05)
        if not app.busy:
            break
    assert not app.busy, "il turno screenshot non si e' concluso"
    parti = [p for c in app.current["contents"] for p in c.get("parts", [])]
    fr = [p["functionResponse"]["response"] for p in parti if "functionResponse" in p]
    assert fr and "_image" not in fr[0], "l'immagine non va nel functionResponse"
    inline = [p for p in parti if "inlineData" in p]
    assert len(inline) == 1, "l'immagine del tool non e' stata aggiunta alla chat"
    assert inline[0]["inlineData"]["data"], inline
    app.render_conversation(); pump(root)
    print("[ok] screenshot: immagine passata al modello e mostrata a video")

    # il system prompt deve descrivere ambiente e cartella di lavoro
    assert SYSTEMS and "AMBIENTE" in SYSTEMS[-1] and lavoro in SYSTEMS[-1]
    print("[ok] system prompt con ambiente e cartella di lavoro")

    # --- elenco modelli dinamico + modello personalizzato -------------------
    modelli, origine = app._codex_model_list()
    slugs = [m["slug"] for m in modelli]
    assert slugs, "elenco modelli ChatGPT vuoto"
    assert any("5.6" in s for s in slugs), slugs      # i nuovi ci sono
    print("[ok] elenco ChatGPT (%s): %s" % (origine, ", ".join(slugs[:4])))

    A.simpledialog.askstring = lambda *a, **k: "gpt-9-inventato"
    app._ask_custom_model("chatgpt")
    pump(root)
    assert app.settings["codex_model"] == "gpt-9-inventato", app.settings
    assert "gpt-9-inventato" in A.load_settings()["custom_models"]["chatgpt"]
    assert "gpt-9-inventato" in [m["slug"] for m in app._codex_model_list()[0]]
    A.simpledialog.askstring = lambda *a, **k: "gemini-9-inventato"
    app._ask_custom_model("gemini")
    pump(root)
    assert app.settings["model"] == "gemini-9-inventato"
    assert "gemini-9-inventato" in app._gemini_model_list()
    A.simpledialog.askstring = lambda *a, **k: "codice; rm -rf /"   # rifiutato
    prima = dict(app.settings)
    app._ask_custom_model("gemini")
    assert app.settings["model"] == prima["model"], "codice non valido accettato"
    A.simpledialog.askstring = lambda *a, **k: None                 # annullato
    app._ask_custom_model("gemini")
    assert app.settings["model"] == prima["model"]
    print("[ok] modello scritto a mano (salvato, validato, annullabile)")

    # torno a un modello normale e verifico il modello REALE riportato
    app.model_pick.set("gemini::gemini-2.5-flash"); app._on_model_pick(); pump(root)
    assert app.last_real_model is None, "cambio modello deve azzerare il reale"
    # due chiamate: la prima rivela il modello reale, la seconda lo deve avere
    # gia' nel prompt di sistema (che viene ricostruito a ogni chiamata)
    NEXT[:] = [
        {"modelVersion": "gemini-2.5-flash-002",
         "candidates": [{"content": {"role": "model", "parts": [
             {"functionCall": {"name": "list_dir", "args": {}}}]}}]},
        {"modelVersion": "gemini-2.5-flash-002",
         "candidates": [{"content": {"role": "model", "parts": [
             {"text": "sono gemini-2.5-flash-002"}]}}]},
    ]
    app.new_chat(); pump(root)
    app.input.insert("1.0", "che modello sei?")
    app.send()
    for _ in range(80):
        pump(root, 5)
        time.sleep(0.05)
        if not app.busy:
            break
    assert app.last_real_model == "gemini-2.5-flash-002", app.last_real_model
    assert "→ gemini-2.5-flash-002" in app.header_sub.cget("text"), \
        app.header_sub.cget("text")
    assert "gemini-2.5-flash-002" in SYSTEMS[-1], SYSTEMS[-1][-400:]
    assert "DIVERSO" in SYSTEMS[-1], "manca l'avviso di modello diverso"
    assert "non ha ancora riportato" in SYSTEMS[-2], "la 1a chiamata non lo sapeva"
    print("[ok] modello reale dal backend: header + prompt di sistema")
    app._show_model_info(); pump(root)
    for w in root.winfo_children():
        if isinstance(w, tk.Toplevel):
            w.destroy()
    print("[ok] finestra dettagli modello")

    # --- scorrimento con rotella / touchpad ---------------------------------
    # riempio la conversazione perche' ci sia davvero da scorrere
    app.current["contents"] = [
        {"role": "model", "parts": [{"text": "riga di prova numero %d\n" % i}]}
        for i in range(120)]
    app.render_conversation(); pump(root)
    app.conv.yview_moveto(0.0); pump(root)

    def frazione():
        return app.conv.yview()[0]

    partenza = frazione()
    # X11 / touchpad a due dita: la rotella arriva come Button-4 / Button-5
    app.conv.event_generate("<Button-5>", x=200, y=200)
    pump(root)
    assert frazione() > partenza, "Button-5 (giu') non ha scorso"
    dopo_giu = frazione()
    app.conv.event_generate("<Button-4>", x=200, y=200)
    pump(root)
    assert frazione() < dopo_giu, "Button-4 (su) non ha scorso"
    print("[ok] rotella X11 (Button-4/5) scorre la conversazione")

    # Windows/macOS/Tk 8.7: evento MouseWheel con delta
    app.conv.yview_moveto(0.0); pump(root)
    p = frazione()
    app.conv.event_generate("<MouseWheel>", delta=-120, x=200, y=200)
    pump(root)
    assert frazione() > p, "MouseWheel delta=-120 non ha scorso"
    print("[ok] rotella con delta (MouseWheel) scorre la conversazione")

    # calcolo degli scatti, senza dipendere da un vero evento
    class E:
        pass
    e = E(); e.num = 5; e.delta = 0
    assert app._wheel_steps(e) == app.WHEEL_UNITS
    e = E(); e.num = 4; e.delta = 0
    assert app._wheel_steps(e) == -app.WHEEL_UNITS
    e = E(); e.num = 0; e.delta = 240
    assert app._wheel_steps(e) == -2 * app.WHEEL_UNITS
    e = E(); e.num = 0; e.delta = -3            # fluido (macOS)
    assert app._wheel_steps(e) == 3
    print("[ok] conversione degli scatti per tutte le convenzioni")

    # rete di sicurezza: rotella sulla barra di stato -> scorre la conversazione
    app.conv.yview_moveto(0.0); pump(root)
    p = frazione()
    app.status.event_generate("<Button-5>", x=5, y=5)
    pump(root)
    print("[ok] rotella fuori dalla conversazione: %s"
          % ("scorre comunque" if frazione() > p else "gestita da Tk"))

    # tasti pagina
    app.conv.yview_moveto(0.0); pump(root)
    p = frazione()
    app._scroll_conv(1, "pages"); pump(root)
    assert frazione() > p, "PageDown non ha scorso"
    app._scroll_conv_to("1.0"); pump(root)
    print("[ok] PageUp/PageDown e Ctrl+Home/End")

    # --- finestre informative -----------------------------------------------
    for f in (app._show_tools, app._show_sysinfo, app._show_jobs):
        f(); pump(root)
    for w in root.winfo_children():
        if isinstance(w, tk.Toplevel):
            w.destroy()
    pump(root)
    print("[ok] finestre Aiuto (strumenti, stato PC, lavori)")

    # ricarica store da disco: verifica persistenza
    chats = app.store.list()
    print("[ok] persistenza - chat salvate su disco:", len(chats))

    root.destroy()
    print("\n=== TUTTO OK ===")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\n!!! ERRORE !!!")
        traceback.print_exc()
        raise SystemExit(1)
