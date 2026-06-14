import os

from dotenv import load_dotenv

from backend.production_app import app, init_db


load_dotenv(dotenv_path=".env")


def env_flag(name, default=False):
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    init_db()
    debug_enabled = env_flag("FLASK_DEBUG", False)
    app.run(
        debug=debug_enabled,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "5000")),
        use_reloader=False,
    )
