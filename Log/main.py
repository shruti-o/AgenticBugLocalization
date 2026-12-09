
import argparse
import json
from pathlib import Path

from agents.log_agent import LogAgent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log_path")
    parser.add_argument(
        "--output",
        default="outputs/log_agent_output.json"
    )
    args = parser.parse_args()

    agent = LogAgent()
    result = agent.analyze(args.log_path)

    output_path = Path(args.output)
    output_path.parent.mkdir(
        parents=True, exist_ok=True
    )

    with output_path.open("w") as f:
        json.dump(result, f, indent=2)

    print(json.dumps(result, indent=2))
    print(f"\nSaved output to {output_path}")


if __name__ == "__main__":
    main()
