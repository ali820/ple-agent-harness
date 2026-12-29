"""Entry point for the PLE WebSocket server.

Delegates to `harness.solve` on each evaluator session.
"""
import taskbridge
import harness


def main() -> None:
    taskbridge.run(harness.solve)


if __name__ == "__main__":
    main()
