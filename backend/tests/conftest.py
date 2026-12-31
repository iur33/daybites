"""Load the Web adapter only for the tests that use it."""

import pytest


@pytest.fixture
def v2(tmp_path):
    from fastapi.testclient import TestClient

    from daybites.database import Sandbox
    from daybites.model import Replay, Response
    from daybites.web.app import create_app
    from daybites.web.storage import provision

    headers = {"X-DayBites-Runtime": "2"}
    store = Sandbox(tmp_path)
    code = provision(store, "test")
    other = provision(store, "other")
    queue = []
    calls = []

    def factory():
        steps = queue.pop(0)

        class Model(Replay):
            async def generate(self, stage, messages, tools, limit):
                calls.append((stage, messages, tools, limit))
                if callable(steps):
                    return await steps(stage, messages, tools, limit)
                return await super().generate(stage, messages, tools, limit)

        return Model(
            [] if callable(steps) else [Response.model_validate(s) for s in steps]
        )

    config = {
        "runtime_assignment": "allowlist",
        "accounts": ["test"],
        "v2_enabled_kinds": ["query"],
    }
    app = create_app(store, factory, runtime_config=config)
    with TestClient(app, headers=headers) as c, TestClient(app, headers=headers) as b:
        for client, pw in ((c, code), (b, other)):
            client.post("/api/session", json={"code": pw}).raise_for_status()
        yield c, b, store, queue, config, calls


@pytest.fixture
def writable(v2):
    v2[4].update(
        v2_enabled_kinds=["query", "meal", "edit", "save"],
        v2_commit_enabled=True,
        v2_media_review=True,
    )
    return v2


@pytest.fixture
def meals(writable):
    """Two named ledger rows under the current routing policy."""
    from test_routing import POLICY
    from test_web import LEDGER, item, save

    c, _, _, _, flags, _ = writable
    flags["v2_policy_version"] = POLICY
    c.post(LEDGER, json=save(item("麦片"), item("果仁", amount=70))).raise_for_status()
    return writable
