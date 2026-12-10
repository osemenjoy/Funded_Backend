import os
import subprocess
import sys
import tempfile
from pathlib import Path


def test_model_import_only_requires_database_settings() -> None:
    """Alembic/model imports must not require JWT or email configuration."""
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["DATABASE_URL"] = "postgresql+psycopg://user:pass@localhost:5432/db"
    env["PYTHONPATH"] = str(repo_root)
    for key in list(env):
        if key.lower() in {"jwt_secret_key", "brevo_sender_email", "brevo_api_key"}:
            env.pop(key)

    script = (
        "import app.modules.auth.models\n"
        "from app.core.db import Base\n"
        "print(','.join(sorted(Base.metadata.tables)))\n"
    )

    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=tmp,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    assert result.returncode == 0, result.stderr
    assert "users" in result.stdout
    assert "email_tokens" in result.stdout
    assert "refresh_tokens" in result.stdout
