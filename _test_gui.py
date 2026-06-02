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

# rete simulata: prima risposta chiede un tool, seconda risponde testo
STEP = {"n": 0}
def fake_call(api_key, contents, model, thinking="Bilanciato", system=None):
    STEP["n"] += 1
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
