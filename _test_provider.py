#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test di regressione headless per provider_chatgpt (nessuna rete reale).
Verifica: solo-stdlib, PKCE, decode JWT/account_id, traduzioni Gemini<->Responses,
conversione tool. Esegui:  python3 _test_provider.py"""

import base64
import hashlib
import json
import sys

import provider_chatgpt as P


def ok(name):
    print("  OK  %s" % name)


def test_pkce():
    v, c = P.make_pkce()
    assert "=" not in v and "=" not in c, "no padding base64url"
    expect = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
    assert c == expect, "challenge = S256(verifier)"
    v2, _ = P.make_pkce()
    assert v != v2, "verifier casuale"
    ok("PKCE S256")


def _fake_jwt(payload):
    head = P._b64url(b'{"alg":"none"}')
    body = P._b64url(json.dumps(payload).encode())
    return "%s.%s.sig" % (head, body)


def test_jwt_account():
    # top-level
    t = _fake_jwt({"chatgpt_account_id": "acc-top"})
    assert P.extract_account_id(t) == "acc-top"
    # sotto il claim auth
    t = _fake_jwt({P.JWT_AUTH_CLAIM: {"chatgpt_account_id": "acc-claim"}})
    assert P.extract_account_id(t) == "acc-claim"
    # fallback organizations[0].id
    t = _fake_jwt({P.JWT_AUTH_CLAIM: {"organizations": [{"id": "org-1"}]}})
    assert P.extract_account_id(t) == "org-1"
    # id_token ha priorita'
    idt = _fake_jwt({"chatgpt_account_id": "from-id"})
    acc = _fake_jwt({"chatgpt_account_id": "from-access"})
    assert P.extract_account_id(acc, idt) == "from-id"
    # token spazzatura -> None
    assert P.extract_account_id("non-un-jwt") is None
    ok("JWT account_id (3 fallback + priorita')")


def test_authorize_url():
    url = P.build_authorize_url("CHAL", "STATE")
    for frag in ["client_id=" + P.CLIENT_ID, "code_challenge=CHAL",
                 "code_challenge_method=S256", "state=STATE",
                 "originator=codex_cli_rs", "id_token_add_organizations=true",
                 "codex_cli_simplified_flow=true",
                 "scope=openid+profile+email+offline_access"]:
        assert frag in url, "manca %s" % frag
    ok("authorize URL")


def test_tools_conversion():
    gem = [{"functionDeclarations": [
        {"name": "read_file", "description": "legge", "parameters": {"type": "object"}},
        {"name": "run_bash", "description": "esegue", "parameters": {"type": "object"}},
    ]}]
    out = P.tools_to_responses(gem)
    assert len(out) == 2
    assert out[0] == {"type": "function", "name": "read_file",
                      "description": "legge", "parameters": {"type": "object"}}
    ok("conversione tool -> Responses")


def test_contents_to_input():
    contents = [
        {"role": "user", "parts": [
            {"text": "ciao"},
            {"inlineData": {"mimeType": "image/png", "data": "ABC"}},
        ]},
        {"role": "model", "parts": [
            {"_codex_reasoning": {"type": "reasoning", "id": "r1",
                                  "encrypted_content": "ENC"}},
            {"functionCall": {"name": "read_file", "args": {"path": "x"},
                              "id": "call_1"}},
        ]},
        {"role": "user", "parts": [
            {"functionResponse": {"name": "read_file",
                                  "response": {"content": "dati"}, "id": "call_1"}},
        ]},
    ]
    items = P.contents_to_input(contents)
    # 1) message user con testo + immagine
    m0 = items[0]
    assert m0["type"] == "message" and m0["role"] == "user"
    assert m0["content"][0] == {"type": "input_text", "text": "ciao"}
    assert m0["content"][1]["type"] == "input_image"
    assert m0["content"][1]["image_url"] == "data:image/png;base64,ABC"
    # 2) reasoning re-iniettato as-is
    assert items[1] == {"type": "reasoning", "id": "r1", "encrypted_content": "ENC"}
    # 3) function_call con arguments stringa JSON e call_id
    fc = items[2]
    assert fc["type"] == "function_call" and fc["name"] == "read_file"
    assert json.loads(fc["arguments"]) == {"path": "x"}
    assert fc["call_id"] == "call_1"
    # 4) function_call_output con call_id e output stringa
    fo = items[3]
    assert fo["type"] == "function_call_output" and fo["call_id"] == "call_1"
    assert json.loads(fo["output"]) == {"content": "dati"}
    ok("contents Gemini -> Responses input")


def test_output_to_parts():
    output = [
        {"type": "reasoning", "id": "r1", "encrypted_content": "ENC",
         "summary": [{"type": "summary_text", "text": "penso..."}]},
        {"type": "message", "role": "assistant",
         "content": [{"type": "output_text", "text": "ecco la risposta"}]},
        {"type": "function_call", "name": "run_bash",
         "arguments": '{"command": "ls"}', "call_id": "call_9"},
    ]
    parts = P._output_items_to_parts(output)
    # reasoning conservato + summary come testo
    assert parts[0]["_codex_reasoning"]["encrypted_content"] == "ENC"
    assert parts[1] == {"text": "penso..."}
    assert parts[2] == {"text": "ecco la risposta"}
    fc = parts[3]["functionCall"]
    assert fc["name"] == "run_bash" and fc["args"] == {"command": "ls"}
    assert fc["id"] == "call_9"
    ok("Responses output -> parts Gemini")


def test_roundtrip_callids():
    """Il call_id deve sopravvivere a output->parts->input (match call/output)."""
    output = [{"type": "function_call", "name": "x", "arguments": "{}",
               "call_id": "C123"}]
    parts = P._output_items_to_parts(output)
    contents = [
        {"role": "model", "parts": parts},
        {"role": "user", "parts": [{"functionResponse": {
            "name": "x", "response": {"ok": 1}, "id": "C123"}}]},
    ]
    items = P.contents_to_input(contents)
    call = [i for i in items if i["type"] == "function_call"][0]
    out = [i for i in items if i["type"] == "function_call_output"][0]
    assert call["call_id"] == out["call_id"] == "C123", "call_id deve combaciare"
    ok("round-trip call_id (call <-> output)")


def main():
    print("Test provider_chatgpt (headless, no rete):")
    for fn in [test_pkce, test_jwt_account, test_authorize_url,
               test_tools_conversion, test_contents_to_input,
               test_output_to_parts, test_roundtrip_callids]:
        fn()
    print("\nTutti i test passati.")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        print("\nFALLITO: %s" % e)
        sys.exit(1)
