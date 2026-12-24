from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMP = ROOT / "custom_components" / "modern_forms_push"


def test_manifest_and_hacs_json() -> None:
    manifest = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    icons = json.loads((COMP / "icons.json").read_text(encoding="utf-8"))

    assert manifest["domain"] == "modern_forms_push"
    assert manifest["version"] == "0.1.0"
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "cloud_push"
    assert "aiomodernforms==0.3.2" in manifest["requirements"]
    assert "aiomodernforms-cloud==0.1.0" in manifest["requirements"]
    assert hacs["homeassistant"] == "2026.12.0"
    assert isinstance(icons, dict)


def test_strings_and_translations_resolved() -> None:
    strings_text = (COMP / "strings.json").read_text(encoding="utf-8")
    en_text = (COMP / "translations" / "en.json").read_text(encoding="utf-8")
    assert "[%key:" not in strings_text
    assert "[%key:" not in en_text
    assert json.loads(strings_text) == json.loads(en_text)


def test_no_plaintext_app_constants() -> None:
    forbidden = [
        "VmnV" + "5uN1R",
        "3ad8" + "vh2j",
        "h808" + "6df68",
        "01d7" + "67a3",
        "a1o7" + "e7nr3nbodk",
    ]
    for path in COMP.rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        for marker in forbidden:
            assert marker not in content, f"Plaintext constant leaked in {path}"
