"""Run a standalone fixture on stdin. Network access requires an explicit flag."""

import argparse
import asyncio
import sys

from pydantic import ValidationError

from .api import Case, Run
from .context import encode
from .harness import Harness
from .infrastructure.site_model import Update
from .model import ModelError, Replay


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use DAYBITES_PY_PROVIDER, DAYBITES_PY_MODEL and the provider's API key (billable).",
    )
    args = parser.parse_args()
    data = sys.stdin.buffer.read()
    if args.live:
        try:
            model = Update.from_environment().chat_model()
        except ValueError as error:
            parser.error(str(error))
        case = Case.model_validate_json(data)
    else:
        case = Run.model_validate_json(data)
        model = Replay(case.responses)
    result = await Harness(model).run(case.request, case.snapshot)
    if isinstance(model, Replay):
        model.check()
    print(encode(result))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValidationError:
        sys.exit("invalid input")
    except (ModelError, TimeoutError) as error:
        sys.exit(str(error) or "request timed out")
