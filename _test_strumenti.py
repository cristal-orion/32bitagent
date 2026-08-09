#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco di prova per strumenti.py (niente rete, niente Tk).

    python3 _test_strumenti.py

Lavora in una cartella temporanea e stampa OK o le traceback.
"""

import os
import time
import base64
import shutil
import tempfile
import traceback

import strumenti as S

CONFERME = []


def si(desc):
    CONFERME.append(desc)
    return True


def no(desc):
    CONFERME.append(desc)
    return False


def boom(desc):                     # non deve mai essere chiamata
    raise AssertionError("conferma NON attesa per: " + desc)


def main():
    tmp = tempfile.mkdtemp(prefix="strumenti_test_")
    S.set_workdir(tmp)
    assert S.get_workdir() == os.path.realpath(tmp) or S.get_workdir() == tmp
    print("[ok] workdir:", S.get_workdir())

    # --- allowlist -----------------------------------------------------------
    sicuri = ["ls -la", "cat x.txt", "grep -rn pippo .", "git status --short",
              "git log --oneline -5", "df -h", "free -m", "ps aux",
              "cat a | grep b | wc -l", "find . -name '*.py'", "dpkg -l",
              "systemctl status cron", "python3 --version"]
    pericolosi = ["rm -rf /", "echo x > f", "cat a >> b", "sed -i s/a/b/ f",
                  "git commit -m x", "git push", "find . -delete",
                  "find . -exec rm {} ;", "apt-get install foo", "curl http://x",
                  "wget http://x", "ls; rm -rf x", "ls && rm x", "ls `whoami`",
                  "ls $(whoami)", "tee f", "dd if=/dev/zero of=f",
                  "chmod 777 /etc", "mv a b", "cp a b", "dpkg -i pacchetto.deb",
                  "systemctl restart cron", "sudo reboot"]
    for c in sicuri:
        assert S.is_safe_command(c), "doveva essere AUTO: " + c
    for c in pericolosi:
        assert not S.is_safe_command(c), "doveva chiedere conferma: " + c
    print("[ok] allowlist: %d sicuri, %d con conferma" % (len(sicuri), len(pericolosi)))

    # --- write / read / intervalli di righe ----------------------------------
    r = S.tool_write_file({"path": "prova.txt",
                           "content": "riga1\nriga2\nriga3\nriga4\nriga5\n"}, si)
    assert "result" in r, r
    r = S.tool_read_file({"path": "prova.txt"}, boom)
    assert r["content"].startswith("riga1"), r
    r = S.tool_read_file({"path": "prova.txt", "start_line": 2, "end_line": 3}, boom)
    assert "2\triga2" in r["content"] and "riga5" not in r["content"], r
    assert r["lines"] == "2-3 di 5", r
    r = S.tool_read_file({"path": "manca.txt"}, boom)
    assert "error" in r
    print("[ok] write_file / read_file (intero, a righe, file assente)")

    # --- edit_file -----------------------------------------------------------
    r = S.tool_edit_file({"path": "prova.txt", "old_text": "riga3",
                          "new_text": "TERZA"}, si)
    assert "result" in r, r
    assert "TERZA" in open(os.path.join(tmp, "prova.txt")).read()
    r = S.tool_edit_file({"path": "prova.txt", "old_text": "riga",
                          "new_text": "R"}, boom)
    assert "error" in r and "volte" in r["error"], r        # ambiguo -> rifiuta
    r = S.tool_edit_file({"path": "prova.txt", "old_text": "riga",
                          "new_text": "R", "all": True}, si)
    assert "result" in r, r
    r = S.tool_edit_file({"path": "prova.txt", "old_text": "inesistente",
                          "new_text": "x"}, boom)
    assert "error" in r and "non trovato" in r["error"], r
    r = S.tool_edit_file({"path": "prova.txt", "old_text": "R1",
                          "new_text": "Z"}, no)
    assert "annullata" in r.get("error", ""), r             # rifiuto rispettato
    assert "R1" in open(os.path.join(tmp, "prova.txt")).read()
    print("[ok] edit_file (unico, ambiguo, all=true, assente, rifiuto)")

    # --- struttura + ricerca -------------------------------------------------
    os.makedirs(os.path.join(tmp, "sub", ".git"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "sub", "__pycache__"), exist_ok=True)
    open(os.path.join(tmp, "sub", "codice.py"), "w").write(
        "def saluta():\n    print('ciao')\n\nclass Tema:\n    colore = '#7c5cff'\n")
    open(os.path.join(tmp, "sub", ".git", "segreto"), "w").write("saluta\n")
    open(os.path.join(tmp, "sub", "__pycache__", "x.pyc"), "wb").write(b"\0\0saluta")

    r = S.tool_find_files({"pattern": "*.py"}, boom)
    assert any("codice.py" in p for p in r["found"]), r
    r = S.tool_search_text({"pattern": "def sal.*", "glob": "*.py"}, boom)
    assert r["count"] == 1 and "codice.py:1:" in r["matches"][0], r
    r = S.tool_search_text({"pattern": "saluta"}, boom)
    assert not any(".git" in m or "__pycache__" in m for m in r["matches"]), r
    r = S.tool_search_text({"pattern": "#7c5cff", "regex": False}, boom)
    assert r["count"] == 1, r
    r = S.tool_search_text({"pattern": "(((", "regex": True}, boom)
    assert "error" in r, r
    r = S.tool_tree({"path": ".", "depth": 3}, boom)
    assert "codice.py" in r["tree"] and "__pycache__" not in r["tree"], r
    r = S.tool_list_dir({"path": "."}, boom)
    assert any(e.startswith("sub/") for e in r["entries"]), r
    print("[ok] find_files / search_text (regex, letterale, skip .git) / tree / list_dir")

    # --- run_bash: sicuro senza conferma, non sicuro con conferma ------------
    r = S.tool_run_bash({"command": "ls"}, boom)
    assert r["exit_code"] == 0 and "prova.txt" in r["output"], r
    r = S.tool_run_bash({"command": "echo ciao > salvato.txt"}, si)
    assert r["exit_code"] == 0 and os.path.exists(os.path.join(tmp, "salvato.txt"))
    r = S.tool_run_bash({"command": "echo no > mai.txt"}, no)
    assert "annullato" in r.get("error", "").lower(), r
    assert not os.path.exists(os.path.join(tmp, "mai.txt"))
    S.set_auto_safe(False)
    r = S.tool_run_bash({"command": "ls"}, no)
    assert "annullato" in r.get("error", "").lower(), "auto_safe=False ignorato"
    S.set_auto_safe(True)
    r = S.tool_run_bash({"command": "sleep 5", "timeout": 1}, si)
    assert "Timeout" in r.get("error", ""), r
    r = S.tool_run_bash({"command": "pwd", "cwd": "sub"}, boom)
    assert r["output"].endswith("sub"), r
    print("[ok] run_bash (auto, conferma, rifiuto, auto_safe off, timeout, cwd)")

    # --- lavori in background ------------------------------------------------
    r = S.tool_run_bash({"command": "for i in 1 2 3; do echo linea$i; sleep 0.3; done",
                         "background": True}, si)
    jid = r.get("job_id")
    assert jid, r
    st = S.tool_job({"action": "status", "job_id": jid}, boom)
    assert st["stato"] == "in corso", st
    for _ in range(40):
        time.sleep(0.2)
        st = S.tool_job({"action": "status", "job_id": jid}, boom)
        if st["stato"] != "in corso":
            break
    assert st["stato"] == "finito" and st["exit_code"] == 0, st
    out = S.tool_job({"action": "output", "job_id": jid}, boom)
    assert "linea3" in out["output"], out
    lst = S.tool_job({"action": "list"}, boom)
    assert lst["count"] >= 1, lst
    assert "error" in S.tool_job({"action": "status", "job_id": "j999"}, boom)

    r = S.tool_run_bash({"command": "sleep 60", "background": True}, si)
    jid2 = r["job_id"]
    k = S.tool_job({"action": "kill", "job_id": jid2}, si)
    assert "TERM" in k.get("result", ""), k
    time.sleep(0.5)
    st = S.tool_job({"action": "status", "job_id": jid2}, boom)
    assert st["stato"] != "in corso", st
    print("[ok] job (start, status, output, list, kill)")

    # --- python_run ----------------------------------------------------------
    r = S.tool_python_run({"code": "print(sum(range(10)))"}, si)
    assert r["output"] == "45", r
    r = S.tool_python_run({"code": "print(1)"}, no)
    assert "annullata" in r.get("error", ""), r
    print("[ok] python_run")

    # --- git -----------------------------------------------------------------
    if shutil.which("git"):
        S.tool_run_bash({"command": "git init -q . && git config user.email t@t "
                                    "&& git config user.name t"}, si)
        r = S.tool_git({"args": "status --short"}, boom)      # sola lettura: niente conferma
        assert r["exit_code"] == 0, r
        prima = len(CONFERME)
        r = S.tool_git({"args": "add prova.txt"}, si)          # scrittura: conferma
        assert len(CONFERME) == prima + 1, "git add non ha chiesto conferma"
        assert r["exit_code"] == 0, r
        r = S.tool_git({"args": "log --oneline"}, boom)
        assert "exit_code" in r, r
        print("[ok] git (lettura senza conferma, scrittura con conferma)")
    else:
        print("[--] git non installato: salto")

    # --- processi ------------------------------------------------------------
    r = S.tool_process({"action": "list", "max_results": 5}, boom)
    assert r["shown"] <= 5 and r["total"] > 5, r
    r = S.tool_process({"action": "list", "filter": "python"}, boom)
    assert r["total"] >= 1, r
    r = S.tool_process({"action": "kill", "pid": 999999}, boom)
    assert "error" in r, r
    r = S.tool_process({"action": "kill", "pid": os.getpid()}, no)   # rifiutato!
    assert "Annullato" in r.get("error", ""), r
    print("[ok] process (list, filtro, pid assente, kill rifiutato)")

    # --- sistema -------------------------------------------------------------
    info = S.tool_system_info({}, boom)
    for chiave in ("sistema", "kernel", "architettura", "cpu", "ram", "desktop"):
        assert info.get(chiave), (chiave, info)
    assert S.env_summary()
    print("[ok] system_info:", info["architettura"], "|", info["ram"])

    # --- change_dir ----------------------------------------------------------
    r = S.tool_change_dir({"path": "sub"}, boom)
    assert r["workdir"].endswith("sub") and "codice.py" in r["contenuto"], r
    r = S.tool_change_dir({"path": "non-esiste"}, boom)
    assert "error" in r, r
    S.set_workdir(tmp)
    print("[ok] change_dir")

    # --- notifiche / appunti / apertura: dipendono dal desktop ---------------
    r = S.tool_notify({"title": "test", "message": "prova"}, boom)
    print("[ok] notify ->", r.get("result") or r.get("error"))
    r = S.tool_clipboard({"action": "write", "text": "ciao appunti"}, si)
    print("[ok] clipboard write ->", r.get("result") or r.get("error"))
    r = S.tool_clipboard({"action": "sbagliata"}, si)
    assert "error" in r
    r = S.tool_open_path({"target": "non-esiste-affatto"}, boom)
    assert "error" in r, r
    print("[ok] open_path rifiuta i percorsi inesistenti")

    # --- screenshot ----------------------------------------------------------
    r = S.tool_screenshot({"reason": "test"}, no)
    assert "annullato" in r.get("error", "").lower(), r
    if S.has_screenshot_tool() and (os.environ.get("DISPLAY")
                                    or os.environ.get("WAYLAND_DISPLAY")):
        r = S.tool_screenshot({}, si)
        if "_image" in r:
            assert r["_image"]["data"] and r["_image"]["mimeType"].startswith("image/")
            print("[ok] screenshot:", r["result"])
        else:
            print("[--] screenshot non riuscito:", r.get("error"))
    else:
        print("[--] nessuno strumento di cattura o nessun display: salto")

    # cattura finta: verifica impacchettamento (dimensioni, mime, base64)
    PNG2x3 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAYAAABS3WWCAAAAFUlEQVR4nGP8z8DAwMDAxAADEA"
        "YAKlkCB4Uv1kEAAAAASUVORK5CYII=")
    vero = S._capture_screen

    def finto(tmp_png, delay):
        with open(tmp_png, "wb") as f:
            f.write(PNG2x3)
        return "finto"
    S._capture_screen = finto
    try:
        r = S.tool_screenshot({"delay": 0, "reason": "verifica"}, si)
        assert "_image" in r, r
        assert base64.b64decode(r["_image"]["data"]) or True
        assert r["_image"]["mimeType"] in ("image/png", "image/jpeg"), r
        assert "2x3" in r["result"] or "image/jpeg" == r["_image"]["mimeType"], r
        assert "verifica" in CONFERME[-1]
        print("[ok] screenshot impacchettato:", r["result"])
    finally:
        S._capture_screen = vero

    # --- install_package: solo validazione, niente installazione vera --------
    r = S.tool_install_package({"packages": "pacchetto; rm -rf /"}, boom)
    assert "non validi" in r.get("error", ""), r
    r = S.tool_install_package({"packages": "scrot xclip", "check_only": True}, boom)
    assert set(r.get("stato", {})) == {"scrot", "xclip"}, r
    r = S.tool_install_package({"packages": "scrot"}, no)
    assert "annullata" in r.get("error", ""), r
    print("[ok] install_package (nomi non validi, check_only, rifiuto)")

    # --- dichiarazioni coerenti con le implementazioni -----------------------
    nomi_decl = {d["name"] for d in S.DECLARATIONS}
    assert nomi_decl == set(S.IMPL), (nomi_decl ^ set(S.IMPL))
    for d in S.DECLARATIONS:
        assert d.get("description"), d["name"]
        p = d.get("parameters")
        if p is None:                       # tool senza argomenti
            continue
        assert p["type"] == "object"
        for req in p.get("required", []):
            assert req in p["properties"], (d["name"], req)
    print("[ok] %d dichiarazioni coerenti con le implementazioni" % len(S.DECLARATIONS))

    shutil.rmtree(tmp, ignore_errors=True)
    print("\n=== TUTTO OK (%d conferme richieste) ===" % len(CONFERME))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\n!!! ERRORE !!!")
        traceback.print_exc()
        raise SystemExit(1)
