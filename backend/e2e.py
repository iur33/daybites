"""Private throwaway API for Playwright, without model access."""

import os
import tempfile
from pathlib import Path

import uvicorn

from daybites.web.app import create_app
from daybites.web.compat import login_hash
from daybites.web.storage import Sandbox, provision

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        os.environ.pop("DAYBITES_PY_LIVE", None)
        os.environ.pop("DAYBITES_CREDENTIAL_KEY", None)
        os.environ["DAYBITES_PY_OFFICIAL"] = "0"
        web_port = int(os.getenv("DAYBITES_TEST_WEB_PORT", "13177"))
        port = int(os.getenv("DAYBITES_API_PORT", "18299"))
        if port == web_port or {3179, 8199}.intersection({port, web_port}):
            raise ValueError("isolated test ports required")
        os.environ["DAYBITES_PUBLIC_ORIGIN"] = f"http://127.0.0.1:{web_port}"
        store = Sandbox(Path(folder))
        # Use the normal account path, then seed predictable codes in this scratch DB only.
        for i in range(46):
            provision(store, f"fixture-{i}", admin=i == 18)
        with store.transaction() as db:
            db.executemany(
                "UPDATE accounts SET login_hash=? WHERE owner=(SELECT owner FROM profiles WHERE name=?)",
                [
                    (login_hash(f"daybites-local-test-only-{i}"), f"fixture-{i}")
                    for i in range(46)
                ],
            )
        flags = None
        model = None
        if os.getenv("DAYBITES_TEST_RUNTIME") == "2":
            from daybites.infrastructure.site_model import PROVIDER_KEYS, WEB_PROVIDERS
            from tests.e2e_provider import Fixture

            # Advertise a configured site to the client. Fixture handles all calls.
            provider = WEB_PROVIDERS[0]
            os.environ.update(
                DAYBITES_PY_LIVE="1",
                DAYBITES_PY_PROVIDER=provider,
                DAYBITES_PY_MODEL="fixture",
            )
            os.environ[PROVIDER_KEYS[provider]] = "fixture-only"
            model = Fixture
            flags = {
                "runtime_assignment": "v2",
                "v2_enabled_kinds": ["query", "meal", "save", "edit"],
                "v2_commit_enabled": True,
                "v2_media_review": True,
                "v2_policy_version": os.getenv("DAYBITES_TEST_POLICY", "parity"),
            }
        uvicorn.run(
            create_app(
                store,
                model,
                runtime_config=flags,
                registration_mode="approval" if flags else "closed",
            ),
            host="127.0.0.1",
            port=port,
            access_log=False,
        )
