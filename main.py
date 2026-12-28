"""Root entrypoint for hosting providers (e.g. bot-hosting.net) that run `python main.py`."""

from app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
