#!/usr/bin/env python3
"""
Cria no HubSpot (uma única vez) as propriedades personalizadas e o formulário
que recebe as submissões do site da Vintalie.

Uso:
  1. Crie uma Service Key na conta HubSpot (substituta dos legados Private
     Apps, cuja criação foi desativada para contas novas em 2026):
         Development > Keys > Service keys > Create service key
       (ou Settings > Integrations > Service Keys)
     Escopos necessários:
       - forms                                -> criar/listar formulários
       - crm.schemas.contacts.read/.write     -> criar as propriedades abaixo
     Requer Super Admin ou permissão "Developer tools".
  2. Salve a chave SOMENTE no arquivo local `.env.local` na raiz do repo
     (ele está no .gitignore e fora do build do Jekyll — nunca commitar):
         HUBSPOT_TOKEN=pat-...
  3. Rode:
         python3 scripts/hubspot/create-form.py --dry-run   # só mostra o payload
         python3 scripts/hubspot/create-form.py --portal-id <portal_id>
     (--portal-id porque o endpoint account-info pode não fazer parte dos
      escopos da chave; o Portal ID é público e já está no _config.yml)

O script é idempotente: propriedades existentes são reutilizadas e, se já
houver um formulário com o mesmo nome, ele não cria outro — apenas imprime
o GUID do existente.

Ao final, são impressos portal_id e form_guid (são públicos, vão para
_config.yml). Apague o `.env.local` e delete a Service Key ao terminar
(o site não precisa dela para receber submissões).
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.hubapi.com"
FORM_NAME = "Vintalie — Site (formulário de contato)"
REPO_ROOT = Path(__file__).resolve().parents[2]

# Opções dos selects: `value` é exatamente o que o <select> do site envia
# (_includes/lead-form.html + _data/servicos.yml). Não mudar sem mudar o site.
SERVICOS = [
    "Estratégia Digital",
    "Branding & Identidade",
    "Marketing de Performance",
    "Tecnologia & Automação",
    "Inteligência de Dados",
    "Ainda não sei",
]
PORTE = [
    ("MEI / Autônomo", "MEI / Autônomo"),
    ("Pequena (1-20)", "Pequena (1–20 pessoas)"),
    ("Média (21-100)", "Média (21–100 pessoas)"),
    ("Grande (100+)", "Grande (100+ pessoas)"),
]
ESTAGIO = [
    "Começando do zero",
    "Estruturando",
    "Escalando",
    "Reformulando",
]


def options(pairs):
    out = []
    for i, item in enumerate(pairs):
        if isinstance(item, tuple):
            value, label = item
        else:
            value = label = item
        out.append({"label": label, "value": value, "displayOrder": i, "hidden": False})
    return out


CUSTOM_PROPERTIES = [
    {
        "name": "servico_de_interesse",
        "label": "Serviço de interesse",
        "description": "Serviço procurado no formulário do site da Vintalie.",
        "groupName": "contactinformation",
        "type": "enumeration",
        "fieldType": "select",
        "formField": True,
        "options": options(SERVICOS),
    },
    {
        "name": "porte_da_empresa",
        "label": "Porte da empresa",
        "description": "Porte informado no formulário do site da Vintalie.",
        "groupName": "contactinformation",
        "type": "enumeration",
        "fieldType": "select",
        "formField": True,
        "options": options(PORTE),
    },
    {
        "name": "estagio",
        "label": "Estágio",
        "description": "Estágio/objetivo informado no formulário do site da Vintalie.",
        "groupName": "contactinformation",
        "type": "enumeration",
        "fieldType": "select",
        "formField": True,
        "options": options(ESTAGIO),
    },
]


def load_token():
    token = os.environ.get("HUBSPOT_TOKEN", "").strip()
    if token:
        return token
    env_file = REPO_ROOT / ".env.local"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("HUBSPOT_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def api(method, path, token, payload=None):
    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode() or "{}")
        except Exception:
            body = {}
        return e.code, body


def fail(label, status, body):
    msg = body.get("message", "") if isinstance(body, dict) else ""
    corr = body.get("correlationId", "") if isinstance(body, dict) else ""
    print(f"ERRO em {label}: HTTP {status} {msg} (correlationId={corr})", file=sys.stderr)
    print("Verifique os escopos da Service Key (forms + crm.schemas.contacts.read/write).", file=sys.stderr)
    sys.exit(1)


def form_payload():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def base_field(name, label, field_type, required):
        field = {
            "objectTypeId": "0-1",
            "name": name,
            "label": label,
            "fieldType": field_type,
            "required": required,
            "hidden": False,
            "dependentFields": [],
        }
        return field

    def dropdown(name, label, required, opts):
        f = base_field(name, label, "dropdown", required)
        f["options"] = opts
        f["defaultValues"] = []
        return f

    email = base_field("email", "E-mail", "email", True)
    email["validation"] = {"blockedEmailDomains": [], "useDefaultBlockList": False}

    servico_opts = options(SERVICOS)
    porte_opts = options(PORTE)
    estagio_opts = options(ESTAGIO)

    return {
        "name": FORM_NAME,
        "formType": "hubspot",
        "archived": False,
        "createdAt": now,
        "updatedAt": now,
        "configuration": {
            "allowLinkToResetKnownValues": False,
            "archivable": True,
            "cloneable": True,
            "createNewContactForNewEmail": True,
            "editable": True,
            "language": "pt-br",
            # A API exige lifecycle stage para contato (0-1) E empresa (0-2);
            # só um deles retorna 400 "Lifecycle stage provided were not valid".
            "lifecycleStages": [
                {"objectTypeId": "0-1", "value": "lead"},
                {"objectTypeId": "0-2", "value": "lead"},
            ],
            "notifyContactOwner": False,
            "notifyRecipients": [],
            "postSubmitAction": {
                "type": "thank_you",
                "value": "Recebido! Obrigado pelo contato — nosso time vai falar com você em breve.",
            },
            "prePopulateKnownValues": False,
            # reCAPTCHA ligado rejeita submissões via API (FORM_HAS_RECAPTCHA_ENABLED)
            "recaptchaEnabled": False,
        },
        "displayOptions": {
            "renderRawHtml": False,
            "submitButtonText": "Quero evoluir minha marca",
            "theme": "default_style",
            "style": {
                "backgroundWidth": "100%",
                "fontFamily": "Arial, sans-serif",
                "helpTextColor": "#333333",
                "helpTextSize": "12px",
                "labelTextColor": "#333333",
                "labelTextSize": "14px",
                "legalConsentTextColor": "#333333",
                "legalConsentTextSize": "12px",
                "submitAlignment": "center",
                "submitColor": "#ec4899",
                "submitFontColor": "#ffffff",
                "submitSize": "16px",
            },
        },
        # A Forms API v3 aceita no máximo 3 campos por grupo (HTTP 400
        # "There are too many fields in this group" acima disso).
        "fieldGroups": [
            {
                "groupType": "default_group",
                "richTextType": "text",
                "richText": "",
                "fields": [
                    base_field("firstname", "Nome", "single_line_text", True),
                    email,
                    base_field("company", "Empresa", "single_line_text", False),
                ],
            },
            {
                "groupType": "default_group",
                "richTextType": "text",
                "richText": "",
                "fields": [
                    dropdown("servico_de_interesse", "Serviço de interesse", True, servico_opts),
                    dropdown("porte_da_empresa", "Porte da empresa", False, porte_opts),
                    dropdown("estagio", "Estágio", False, estagio_opts),
                ],
            },
            {
                "groupType": "default_group",
                "richTextType": "text",
                "richText": "",
                "fields": [
                    base_field("message", "Mensagem", "multi_line_text", False),
                ],
            },
        ],
        "legalConsentOptions": {"type": "none"},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="imprime os payloads e não chama a API")
    ap.add_argument("--portal-id", default="", help="Portal ID (opcional; tentamos via account-info)")
    args = ap.parse_args()

    if args.dry_run:
        print("== propriedades ==")
        print(json.dumps(CUSTOM_PROPERTIES, ensure_ascii=False, indent=2))
        print("== formulário ==")
        print(json.dumps(form_payload(), ensure_ascii=False, indent=2))
        return

    token = load_token()
    if not token:
        print("Token não encontrado: defina HUBSPOT_TOKEN ou crie .env.local na raiz do repo.", file=sys.stderr)
        print("Não cole o token no chat nem commite este arquivo.", file=sys.stderr)
        sys.exit(1)

    portal_id = args.portal_id
    if not portal_id:
        status, body = api("GET", "/account-info/v3/details", token)
        if status == 200:
            portal_id = str(body.get("portalId", ""))
        else:
            print(f"Aviso: account-info retornou HTTP {status}; informe --portal-id se necessário.", file=sys.stderr)

    for prop in CUSTOM_PROPERTIES:
        status, body = api("GET", f"/crm/v3/properties/contacts/{prop['name']}", token)
        if status == 200:
            existing = {o.get("value") for o in body.get("options", [])}
            wanted = {o["value"] for o in prop["options"]}
            if existing and existing != wanted:
                print(f"AVISO: propriedade '{prop['name']}' já existe com opções diferentes: {sorted(existing)}", file=sys.stderr)
                print(f"       esperado pelo site: {sorted(wanted)}", file=sys.stderr)
            else:
                print(f"Propriedade já existe: {prop['name']}")
            continue
        if status != 404:
            fail(f"GET propriedade {prop['name']}", status, body)
        status, body = api("POST", "/crm/v3/properties/contacts", token, prop)
        if status not in (200, 201):
            fail(f"criar propriedade {prop['name']}", status, body)
        print(f"Propriedade criada: {prop['name']}")

    status, body = api("GET", "/marketing/v3/forms?limit=100&formTypes=hubspot", token)
    if status != 200:
        fail("listar formulários", status, body)
    for form in body.get("results", []):
        if form.get("name") == FORM_NAME:
            print(f"\nFormulário já existe (nada criado): name={FORM_NAME!r}")
            print(f"portal_id: {portal_id}")
            print(f"form_guid: {form.get('id')}")
            return

    status, body = api("POST", "/marketing/v3/forms", token, form_payload())
    if status not in (200, 201):
        fail("criar formulário", status, body)

    print("\nFormulário criado com sucesso:")
    print(f"portal_id: {portal_id}")
    print(f"form_guid: {body.get('id')}")
    print(f"name: {body.get('name')}")
    print("\nPreencha hubspot.portal_id / hubspot.form_guid no _config.yml,")
    print("apague o .env.local e delete a Service Key.")


if __name__ == "__main__":
    main()
