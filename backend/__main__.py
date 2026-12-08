"""Run the local Audio2Video API using the project environment contract."""

from __future__ import annotations


def main() -> None:
    import uvicorn

    from .config import get_settings

    settings = get_settings()
    uvicorn.run("backend.app:app", host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
