"""Offline self-hosted configuration and real application routes with a fake upstream."""

import asyncio
import base64
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_agent import answer
from test_runtime_web import HEAD, TURNS, query
from test_web import LAB, LEDGER, SESSION, form

from daybites.database import Sandbox
from daybites.infrastructure.site_model import (
    PROVIDER_KEYS,
    WEB_PROVIDERS,
    SiteModel,
    Update,
)
from daybites.model import ENDPOINTS
from daybites.web import voice
from daybites.web.app import create_app
from daybites.web.storage import provision, set_admin

URL = "/api/site-model"
CONFIG = {"provider": "deepseek", "model": "test-1", "apiKey": "fixture-only-key"}
BASE = "http://127.0.0.1:3000"


@pytest.fixture
def site(tmp_path, monkeypatch):
    for k in (
        "PY_LIVE", "PY_PROVIDER", "PY_MODEL", "PY_KEY", "CREDENTIAL_KEY",
        "OPENAI_API_KEY", "DEEPSEEK_API_KEY",
        "PUBLIC_ORIGIN", "TENCENT_SECRET_ID", "TENCENT_SECRET_KEY",
    ):
        monkeypatch.delenv("DAYBITES_" + k, raising=False)
    store = Sandbox(tmp_path)
    admin = provision(store, "first", admin=True)
    member = provision(store, "second")
    return store, admin, member


def login(app, code, base=BASE):
    client = TestClient(app, base_url=base, headers=HEAD)
    client.post(SESSION, json={"code": code}).raise_for_status()
    return client


def test_fresh_site_never_activates_ambient_credentials(site, monkeypatch):
    store, admin, _ = site
    monkeypatch.setenv("DAYBITES_PY_MODEL", "example-model")
    for variable in PROVIDER_KEYS.values():
        monkeypatch.setenv(variable, "unused-fixture")
    c = login(create_app(store), admin)
    settings = c.get(URL).raise_for_status().json()
    assert settings["source"] == "none" and settings["enabled"] is False
    assert settings["provider"] is None and not settings["voiceProviders"]
    assert settings["availableProviders"] == list(WEB_PROVIDERS)
    assert not c.get(LEDGER).json()["analysisEnabled"]


@pytest.mark.parametrize("filename", ["README.md", ".env.example"])
def test_first_run_guides_exclude_upgrade_only_providers(filename):
    root = Path(__file__).resolve().parents[2]
    text = (root / filename).read_text(encoding="utf-8").casefold()
    for provider in ENDPOINTS.keys() - set(WEB_PROVIDERS):
        assert provider not in text
        assert urlsplit(ENDPOINTS[provider]).hostname not in text
        assert PROVIDER_KEYS[provider].casefold() not in text


def test_permissions_input_and_transfer(site):
    store, admin, member = site
    app = create_app(store)
    c = login(app, admin)
    for client, status in [(TestClient(app), 401), (login(app, member), 403)]:
        assert client.get(URL).status_code == status
        assert client.put(URL, json=CONFIG).status_code == status
        assert client.delete(URL).status_code == status
    assert c.get(URL).json()["source"] == "none"
    assert c.get(URL).json()["availableProviders"] == ["openai", "deepseek"]
    assert not c.get(LEDGER).json()["analysisEnabled"]
    assert "analysisProvider" not in c.get(LEDGER).json()
    assert (
        login(app, admin, "http://other.example").put(URL, json=CONFIG).status_code
        == 403
    )
    assert (
        c.put(URL, json=CONFIG, headers={"Origin": "https://other.example"}).status_code
        == 403
    )
    for patch in [
        {"provider": "unknown"},
        {"provider": "paratera"},
        {"baseUrl": "https://other.example"},
        {"model": ""},
        {"model": "a" * 161},
        {"apiKey": ""},
        {"apiKey": "x\ny"},
        {"apiKey": "k" * 1025},
    ]:
        resp = c.put(URL, json={**CONFIG, **patch})
        assert resp.status_code == 400 and CONFIG["apiKey"] not in resp.text
    assert c.put(URL, json=CONFIG).is_success
    set_admin(store, "second")
    assert c.delete(URL).status_code == 403
    assert c.get(URL).status_code == 403
    assert login(app, member).delete(URL).is_success


@pytest.mark.parametrize("provider", ["paratera", "deepseek", "openai"])
def test_save_restart_call_clear(site, provider, monkeypatch):
    store, admin, member = site
    choices = ["openai", "deepseek"]
    speech = []
    if provider == "paratera":
        # Seed an encrypted record created before the web choices were narrowed.
        config = SiteModel(store)
        with store.transaction() as db:
            config.write(db, Update(**{**CONFIG, "provider": provider}))
        choices.append(provider)
        speech.append("glm")
    app = create_app(store)
    c = login(app, admin)
    assert c.get(URL).json()["availableProviders"] == choices
    response = c.put(URL, json={**CONFIG, "provider": provider})
    assert response.json() == {
        "provider": provider,
        "model": CONFIG["model"],
        "source": "saved",
        "enabled": True,
        "availableProviders": choices,
        "voiceProviders": speech,
    }
    assert c.get(LEDGER).json()["analysisEnabled"]
    assert CONFIG["apiKey"].encode() not in store.path.read_bytes()
    flags = {"runtime_assignment": "v2", "v2_enabled_kinds": ["query"]}
    app = create_app(store, runtime_config=flags)
    c = login(app, admin)
    user = login(app, member)
    assert c.get(URL).json() == response.json()
    assert user.get(SESSION).json()["account"]["modelProvider"] == provider
    assert user.get(SESSION).json()["account"]["voiceProviders"] == speech
    assert user.get(LEDGER).json()["analysisProvider"] == provider
    assert CONFIG["apiKey"] not in c.get(SESSION).text
    requests = []

    async def fake(client, request, **kw):
        assert not client.follow_redirects
        requests.append(request)
        return httpx.Response(
            200,
            request=request,
            json={"choices": [answer([], action="keep", reply="目标待设置。")]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", fake)
    text = "我的每日目标是多少？"
    user.post(LAB, data=form(text=text)).raise_for_status()
    user.post(TURNS, data=query(text=text)).raise_for_status()
    assert len(requests) == 2
    for req in requests:
        assert (
            req.url.host
            == {
                "paratera": "llmapi.paratera.com",
                "openai": "api.openai.com",
                "deepseek": "api.deepseek.com",
            }[provider]
        )
        assert req.url.scheme == "https"
        assert req.headers["authorization"] == "Bearer " + CONFIG["apiKey"]
        body = json.loads(req.content)
        assert body["model"] == CONFIG["model"]
        assert ("max_completion_tokens" in body) == (provider == "openai")
        assert ("thinking" in body) == (provider != "openai")
        assert CONFIG["apiKey"].encode() not in req.content
    if provider != "paratera":
        with pytest.raises(HTTPException) as exc:
            asyncio.run(voice.transcribe(b"unused", SiteModel(store).current))
        assert exc.value.status_code == 503 and len(requests) == 2
    assert c.delete(URL).json()["source"] == "none"
    assert c.get(URL).json()["availableProviders"] == ["openai", "deepseek"]
    assert c.put(URL, json={**CONFIG, "provider": "paratera"}).status_code == 400
    assert not user.get(LEDGER).json()["analysisEnabled"]
    assert user.post(LAB, data=form(text=text)).status_code == 503
    assert not SiteModel(store) and len(requests) == 2


def test_binding_and_recovery(site, monkeypatch):
    store, admin, _ = site
    monkeypatch.setenv("DAYBITES_CREDENTIAL_KEY", base64.b64encode(bytes(32)).decode())
    c = login(create_app(store), admin)
    assert c.put(URL, json=CONFIG).is_success
    assert not (store.path.parent / ".daybites-credential.key").exists()
    before = SiteModel(store)()
    assert c.put(
        URL, json={**CONFIG, "provider": "openai", "apiKey": "replacement"}
    ).is_success
    assert (
        before.provider == "deepseek"
        and before.key.get_secret_value() == CONFIG["apiKey"]
    )
    assert SiteModel(store)().key.get_secret_value() == "replacement"
    with store.transaction() as db:
        db.execute(
            "UPDATE site_meta SET value=replace(value,'openai','deepseek') WHERE key='site_model'"
        )
    assert not SiteModel(store)
    assert c.put(URL, json=CONFIG).is_success
    monkeypatch.setenv("DAYBITES_CREDENTIAL_KEY", base64.b64encode(b"x" * 32).decode())
    assert not SiteModel(store)
    monkeypatch.setenv("DAYBITES_CREDENTIAL_KEY", "invalid")
    c = login(create_app(store), admin)
    assert c.get(URL).json()["enabled"] is False
    assert c.put(URL, json=CONFIG).status_code == 503
    assert c.delete(URL).is_success


@pytest.mark.parametrize("live", ["0", "1"])
def test_environment_priority(site, monkeypatch, live):
    store, admin, _ = site
    monkeypatch.setenv("DAYBITES_PY_LIVE", live)
    monkeypatch.setenv("DAYBITES_PY_MODEL", "mock")
    monkeypatch.setenv("DAYBITES_PY_KEY", "env-fixture")
    c = login(create_app(store), admin)
    status = c.get(URL)
    assert status.json()["enabled"] == (live == "1")
    assert status.json()["provider"] == ("paratera" if live == "1" else None)
    assert status.json()["source"] == "environment" and "env-fixture" not in status.text
    assert c.put(URL, json=CONFIG).status_code == 409
    assert c.delete(URL).status_code == 409


@pytest.mark.parametrize("provider", ["openai", "deepseek", "paratera"])
def test_deployer_selects_provider_without_reusing_saved_key(site, monkeypatch, provider):
    store, admin, member = site
    assert login(create_app(store), admin).put(URL, json=CONFIG).is_success
    monkeypatch.setenv("DAYBITES_PY_LIVE", "1")
    monkeypatch.setenv("DAYBITES_PY_PROVIDER", provider)
    monkeypatch.setenv("DAYBITES_PY_MODEL", "selected")
    monkeypatch.setenv("DAYBITES_OPENAI_API_KEY", "openai-fixture")
    monkeypatch.setenv("DAYBITES_DEEPSEEK_API_KEY", "deepseek-fixture")
    monkeypatch.setenv("DAYBITES_PY_KEY", "paratera-fixture")
    monkeypatch.setenv("DAYBITES_TENCENT_SECRET_ID", "id")
    monkeypatch.setenv("DAYBITES_TENCENT_SECRET_KEY", "secret")
    c = login(create_app(store), member)
    account = c.get(SESSION).json()["account"]
    assert account["modelProvider"] == provider
    assert account["voiceProviders"] == (["tencent", "glm"] if provider == "paratera" else [])
    assert c.get(LEDGER).json()["analysisProvider"] == provider
    for model in (Update.from_environment().chat_model(), SiteModel(store)()):
        assert model.provider == provider and model.model == "selected"
        assert model.key.get_secret_value() == provider + "-fixture"
    monkeypatch.delenv("DAYBITES_PY_LIVE")
    restored = SiteModel(store)()
    assert restored.provider == CONFIG["provider"]
    assert restored.key.get_secret_value() == CONFIG["apiKey"]


def test_changing_only_the_provider_never_moves_an_environment_key(site, monkeypatch):
    store, _, _ = site
    monkeypatch.setenv("DAYBITES_PY_LIVE", "1")
    monkeypatch.setenv("DAYBITES_PY_MODEL", "mock")
    monkeypatch.setenv("DAYBITES_PY_KEY", "legacy-credential")
    monkeypatch.setenv("DAYBITES_PY_PROVIDER", "openai")
    assert SiteModel(store).invalid_environment
    monkeypatch.setenv("DAYBITES_DEEPSEEK_API_KEY", "other-credential")
    assert SiteModel(store).invalid_environment
    monkeypatch.delenv("DAYBITES_PY_PROVIDER")
    assert SiteModel(store).invalid_environment
    monkeypatch.delenv("DAYBITES_PY_KEY")
    assert SiteModel(store).invalid_environment


@pytest.mark.parametrize("provider", ["", "invalid", "https://other.example"])
def test_bad_provider_never_falls_back(site, monkeypatch, provider, caplog):
    store, admin, _ = site
    monkeypatch.setenv("DAYBITES_PY_LIVE", "1")
    monkeypatch.setenv("DAYBITES_PY_PROVIDER", provider)
    monkeypatch.setenv("DAYBITES_PY_MODEL", "selected")
    monkeypatch.setenv("DAYBITES_PY_KEY", "private-fixture")
    status = login(create_app(store), admin).get(URL)
    assert status.json()["invalidEnvironment"] and status.json()["provider"] is None
    assert not status.json()["voiceProviders"]
    with pytest.raises(ValueError, match="DAYBITES_PY_PROVIDER"):
        Update.from_environment()
    assert "private-fixture" not in caplog.text + status.text


def test_cli_does_not_inherit_legacy_web_default(site, monkeypatch):
    monkeypatch.setenv("DAYBITES_PY_LIVE", "1")
    monkeypatch.setenv("DAYBITES_PY_MODEL", "mock")
    monkeypatch.setenv("DAYBITES_PY_KEY", "env-fixture")
    with pytest.raises(ValueError, match="DAYBITES_PY_PROVIDER"):
        Update.from_environment()


@pytest.mark.parametrize("secret", [None, "", "invalid key"])
def test_bad_environment_disables_only_recognition(site, monkeypatch, secret):
    store, admin, _ = site
    monkeypatch.setenv("DAYBITES_PY_LIVE", "1")
    monkeypatch.setenv("DAYBITES_PY_MODEL", "test")
    if secret is not None:
        monkeypatch.setenv("DAYBITES_PY_KEY", secret)
    c = login(create_app(store), admin)
    assert not c.get(LEDGER).json()["analysisEnabled"]
    assert c.get(URL).json()["invalidEnvironment"]
    assert c.get(URL).json()["provider"] is None
    assert c.put(URL, json=CONFIG).status_code == 409


def test_food_catalog_without_any_model_survives_restart(site):
    from test_runtime_web import assert_confirmed, draft, path, propose

    store, _, member = site
    flags = {
        "runtime_assignment": "v2",
        "v2_enabled_kinds": ["query", "meal", "save", "edit"],
        "v2_commit_enabled": True,
        "v2_policy_version": "v2.continuity.portions.evidence.nutrition.routing",
    }
    c = login(create_app(store, runtime_config=flags), member)
    assert c.get(SESSION).json()["account"]["modelProvider"] is None
    ask = c.post(TURNS, data=query(text="去皮烤鸡腿150克热量"))
    assert "261" in ask.raise_for_status().json()["result"]["display"]["reply"]
    task = c.post(TURNS, data=query(kind="meal", text="带骨烤鸡腿200克")).raise_for_status().json()
    assert task["result"]["display"]["foods"][0]["weight"] == "bone_in"
    response = c.post("/api/food-catalog", json={"portion":{
        "code":"us:172380", "gross":200, "discard":50
    }}).raise_for_status().json()
    revised = propose(c, draft(response["food"], parent=task))
    c.close()
    other = login(create_app(Sandbox(store.path.parent, create=False), runtime_config=flags), member)
    assert other.get(LEDGER).json()["entries"] == []
    resumed = other.get(path(revised)).raise_for_status().json()
    assert resumed["result"]["display"]["originalDraft"]["foods"][0]["amount"] == 200
    assert_confirmed(other, resumed)
    entries = other.get(LEDGER).json()["entries"]
    assert len(entries) == 1 and entries[0]["nutrition"]["kcal"] == 261
    assert other.get(SESSION).json()["account"]["quota"]["used"] == 0
