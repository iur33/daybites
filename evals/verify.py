"""One-shot checks for a remote development copy. Never loads live configuration."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PY = [sys.executable, "-B", "-X", "utf8"]
STRATEGY = "v2.continuity.portions.evidence.nutrition"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--browsers", nargs="+", choices=("msedge", "chromium", "webkit"), default=[]
    )
    args = cli.parse_args()
    if any(
        (ROOT / f).exists()
        for f in (".env", ".env.local", ".env.production", ".env.production.local")
    ):
        raise SystemExit("Use a clean stage. No Next.js environment files.")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            (
                "DAYBITES_",
                "LAB_",
                "NEXT_PUBLIC_",
                "PYTHONPATH",
                "NODE_OPTIONS",
                "PYTEST_",
            )
        )
    }
    env.update(
        PYTHONDONTWRITEBYTECODE="1",
        NEXT_TELEMETRY_DISABLED="1",
        DAYBITES_TEST_PYTHON=sys.executable,
        DAYBITES_API_PORT="18299",
        DAYBITES_TEST_WEB_PORT="13177",
        DAYBITES_CHAT="1",
    )

    def run(cmd, *, directory=ROOT, source=None, **settings):
        print(">", " ".join(cmd), flush=True)
        subprocess.run(
            cmd,
            cwd=directory,
            env={**env, **settings},
            check=True,
            stdin=source or subprocess.DEVNULL,
        )

    run([*PY, "evals/core/check.py"])
    # Check whole packages so a new test or implementation cannot fall
    # outside the same lint rules by omission from a file list.
    run(
        [
            *PY,
            "-m",
            "ruff",
            "check",
            "--extend-select",
            "E9,F,I,C4",
            "agent_core",
            "runtime_adapters",
            "reference_app",
            "daybites",
            "tests",
            "e2e.py",
            "../evals",
        ],
        directory=BACKEND,
    )
    run([*PY, "-m", "pytest", "-q", "tests", "--tb=short"], directory=BACKEND)
    with (BACKEND / "tests/legacy-transitions.jsonl").open("rb") as fixtures:
        run([*PY, "compare.py"], directory=BACKEND, source=fixtures)
    run([*PY, "evals/daybites/acceptance.py"])
    run(
        [
            *PY,
            "evals/daybites/acceptance.py",
            "--policies",
            STRATEGY + ".routing",
            "--cases",
            "polite",
            "choice",
            "aside",
        ]
    )
    run(["node", "--import", "tsx", "--test", "tests/*.test.ts"])
    run(["node", "node_modules/typescript/bin/tsc", "--noEmit", "--pretty", "false"])
    if not args.browsers:
        return
    run(["node", "node_modules/next/dist/bin/next", "build", "--webpack"])
    manifest = json.loads((ROOT / ".next/routes-manifest.json").read_bytes())
    routes = [
        r["destination"]
        for r in manifest["rewrites"]["afterFiles"]
        if r["source"] == "/api/:path*"
    ]
    if routes != ["http://127.0.0.1:18299/api/:path*"]:
        raise SystemExit("Unexpected test proxy destination")
    for engine in args.browsers:
        run(["node", "tests/architecture.mjs"], DAYBITES_TEST_BROWSER=engine)
        for version, policy in [
            ("1", "parity"),
            ("2", "parity"),
            ("2", STRATEGY),
            ("2", STRATEGY + ".routing"),
        ]:
            print(engine, version, policy, flush=True)
            run(
                [
                    "node",
                    "node_modules/@playwright/test/cli.js",
                    "test",
                    "--reporter=list",
                ],
                DAYBITES_TEST_RUNTIME=version,
                DAYBITES_TEST_POLICY=policy,
                DAYBITES_TEST_BROWSER=engine,
            )
    print("All requested checks passed.", flush=True)


if __name__ == "__main__":
    main()
