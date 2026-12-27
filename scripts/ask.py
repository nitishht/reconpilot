"""Ask the agent one question, with the real model.

Run:  python -m scripts.ask "Which payments never reached the bank?"
"""

import sys

from dotenv import load_dotenv

from reconpilot.agent.loop import run_agent
from reconpilot.clients.base import ApiError


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python -m scripts.ask "your question"')
    sys.stdout.reconfigure(encoding="utf-8")  # the Windows console may not know the rupee sign
    load_dotenv()
    try:
        result = run_agent(sys.argv[1])
    except ApiError as error:
        raise SystemExit(f"The model did not answer. {error}") from error
    for s in result.steps:
        error = f"  ERROR {s['error']}" if s["error"] else ""
        print(f"step {s['step']}: {s['tool']}({s['args']})  {s['ms']} ms{error}")
    print(f"\n{result.answer}\n\n[{result.stopped_reason}, {result.tool_calls} tool calls]")


if __name__ == "__main__":
    main()
