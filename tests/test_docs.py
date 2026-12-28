"""La documentación acompaña a la configuración: una variable nueva no puede quedarse sin describir."""

from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = {"testing", "data_dir"}
VARIABLES = sorted(name.upper() for name in Settings.model_fields if name not in INTERNAL)


@pytest.mark.parametrize("variable", VARIABLES)
def test_variable_is_documented(variable: str) -> None:
    rows = [line for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if line.startswith("|")]
    assert any(f"`{variable}`" in row for row in rows), f"{variable} falta en la tabla de README.md"
    example = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert any(line.startswith(f"{variable}=") for line in example), f"{variable} falta en .env.example"
