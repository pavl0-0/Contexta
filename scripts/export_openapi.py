"""Export and validate OpenAPI 3.1 specification (YAML & JSON) from FastAPI app."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from app.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Contexta OpenAPI 3.1 specification.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "docs" / "api",
    )
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()

    app = create_app()
    schema = app.openapi()

    if args.validate:
        assert schema["openapi"].startswith("3.1"), f"Unexpected OpenAPI version: {schema['openapi']}"
        assert len(schema["paths"]) >= 30, f"Too few endpoints: {len(schema['paths'])}"
        assert "/api/v1/proposals/{proposal_id}/approve" in schema["paths"]
        assert "/api/v1/events/context" in schema["paths"]
        assert "/api/v1/voice/structure" in schema["paths"]
        # Verify BR-F-03: NO DELETE operation on /api/v1/proposals/{proposal_id}
        proposal_ops = schema["paths"].get("/api/v1/proposals/{proposal_id}", {})
        assert "delete" not in proposal_ops, "BR-F-03 violated: DELETE proposal must not exist!"

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / "openapi.json"
    yaml_path = args.out_dir / "openapi.yaml"

    json_path.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    yaml_path.write_text(
        yaml.safe_dump(schema, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8",
    )
    total_ops = sum(
        len([m for m in methods if m in ("get", "post", "put", "patch", "delete")])
        for methods in schema["paths"].values()
    )
    print(f"OpenAPI {schema['openapi']} exported successfully: {len(schema['paths'])} paths, {total_ops} operations")
    print(f"  JSON: {json_path}")
    print(f"  YAML: {yaml_path}")


if __name__ == "__main__":
    main()
