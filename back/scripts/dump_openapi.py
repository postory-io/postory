"""Write back/openapi.json from the FastAPI app, and back/openapi.v1.json — the
public API's own document, as ``GET /api/v1/openapi.json`` serves it. Committed
so FE type generation and the CI drift check never need a running server."""
import json
import os
import subprocess
import sys
from pathlib import Path


BACK = Path(__file__).resolve().parents[1]
OUT = BACK / "openapi.json"
OUT_V1 = BACK / "openapi.v1.json"


def _write(path: Path, doc: dict) -> None:
    # sort_keys + indent so the file diffs cleanly instead of reshuffling.
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {path}")


def main() -> None:
    # An imported helper may share a live development app. Generate in the same CLI's
    # fresh process rather than changing that app's settings or cached schemas.
    if __name__ != "__main__":
        subprocess.run([sys.executable, "-m", "scripts.dump_openapi"], cwd=BACK, check=True)
        return
    # Committed contracts describe cloud capability, even on a developer's installation.
    # Set this only in the generator process, before any application import.
    os.environ["ENVIRONMENT"] = "test"
    from app.api.routes.v1 import public_openapi
    from app.main import app

    _write(OUT, app.openapi())
    _write(OUT_V1, public_openapi(app))


if __name__ == "__main__":
    main()
