"""Write what ``/docs/api`` reads beside the contract: front/src/content/api/openapi.v1.json (a copy of
back/openapi.v1.json) and reference.json (each operation's scope and rate class, the rate limits, the error codes).

Run after ``python -m scripts.dump_openapi``, from back/: ``python -m scripts.dump_api_reference``. The front's
docs tests fail when an operation of the contract is missing here."""
from __future__ import annotations

import json
from pathlib import Path

BACK = Path(__file__).resolve().parents[1]
OPENAPI_V1 = BACK / "openapi.v1.json"
OPERATION_KEY = "x-postory-operation"


def _json(doc: dict) -> str:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def reference(openapi: dict) -> dict:
    """What ``/docs/api`` shows beside the contract."""
    import app.main  # noqa: F401 — fills the operation registry
    from app.api.v1_invoke import PROBLEM_TYPE_BASE, STATUS_BY_CODE, operation_spec
    from app.config import Settings
    from app.mcp.ratelimit import _WINDOW_NAMES, _WINDOWS, RateClass

    operations = {}
    for item in openapi["paths"].values():
        for op in item.values():
            name = op.get(OPERATION_KEY)
            if name and name not in operations:
                spec = operation_spec(name)
                operations[name] = {"scope": spec.scope, "rate_class": spec.rate_class.value}
    fields = Settings.model_fields
    # PUBLISH is no operation's own class: a publish, a schedule and a reply take it inside their call.
    used = {entry["rate_class"] for entry in operations.values()} | {RateClass.PUBLISH.value}
    rate_limits = {
        cls.value: [
            {"per": _WINDOW_NAMES[window], "limit": fields[setting].default}
            for window, _seconds, setting in windows
        ]
        for cls, windows in _WINDOWS.items()
        if windows and cls.value in used
    }
    return {
        "problem_type_base": PROBLEM_TYPE_BASE,
        "operations": dict(sorted(operations.items())),
        "rate_limits": dict(sorted(rate_limits.items())),
        "errors": [
            {"code": code, "status": status}
            for code, status in sorted(STATUS_BY_CODE.items(), key=lambda kv: (kv[1], kv[0]))
            if code not in {"local_subscription_disabled", "local_subscription_refused"}
        ],
    }


def main(out: Path | None = None) -> None:
    out = out or BACK.parent / "front/src/content/api"
    v1 = json.loads(OPENAPI_V1.read_text(encoding="utf-8"))
    # Written as dump_openapi writes the contract, so the copy diffs with it.
    (out / "openapi.v1.json").write_text(json.dumps(v1, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "reference.json").write_text(_json(reference(v1)), encoding="utf-8")
    print(f"wrote {out}/openapi.v1.json and reference.json")


if __name__ == "__main__":
    import sys

    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
