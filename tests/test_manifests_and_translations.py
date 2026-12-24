from __future__ import annotations

import json
from pathlib import Path
import re
import struct

ROOT = Path(__file__).resolve().parent.parent
COMP = ROOT / "custom_components" / "modern_forms_push"


def test_manifest_and_hacs_json() -> None:
    manifest = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    icons = json.loads((COMP / "icons.json").read_text(encoding="utf-8"))

    assert manifest["domain"] == "modern_forms_push"
    assert manifest["version"] == "0.1.1"
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "cloud_push"
    assert "zeroconf" in manifest["dependencies"]
    assert manifest["codeowners"] == ["@edalquist"]
    assert manifest["documentation"] == "https://github.com/edalquist/ha-modern-forms-push"
    assert manifest["issue_tracker"] == "https://github.com/edalquist/ha-modern-forms-push/issues"
    assert "aiomodernforms>=0.3.1,<0.4" in manifest["requirements"]
    assert "aiomodernforms-cloud==0.1.1" in manifest["requirements"]
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])
    assert hacs["homeassistant"] == "2026.12.0"
    assert isinstance(icons, dict)


def test_pyproject_requires_python_312_plus() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'requires-python\s*=\s*">=3\.(\d+)"', pyproject)
    assert match is not None
    assert int(match.group(1)) >= 12


def test_services_yaml_targets_integration_and_int_examples() -> None:
    text = (COMP / "services.yaml").read_text(encoding="utf-8")
    integrations = re.findall(r"^\s*integration:\s*(\S+)\s*$", text, re.MULTILINE)
    assert integrations == ["modern_forms_push"] * 4
    examples = re.findall(r"^\s*example:\s*(.+?)\s*$", text, re.MULTILINE)
    assert len(examples) == 2
    for example in examples:
        assert not example.startswith(('"', "'"))
        value = int(example)
        assert 1 <= value <= 1440


def test_strings_and_translations_resolved() -> None:
    strings_text = (COMP / "strings.json").read_text(encoding="utf-8")
    en_text = (COMP / "translations" / "en.json").read_text(encoding="utf-8")
    assert "[%key:" not in strings_text
    assert "[%key:" not in en_text
    data = json.loads(strings_text)
    assert data == json.loads(en_text)

    # No single-quoted placeholders (hassfest rejects them).
    assert re.search(r"'\{[a-zA-Z0-9_]+\}'", strings_text) is None
    assert re.search(r"'\{[a-zA-Z0-9_]+\}'", en_text) is None

    # MF-19: options.error and wrong_device keys present
    assert set(data["options"]["error"]) >= {
        "cannot_connect",
        "invalid_auth",
        "wrong_device",
    }
    assert "wrong_device" in data["config"]["error"]
    assert "reconfigure_successful" in data["config"]["abort"]

    # MF-30: data_description keys cover data keys
    for section, step in (
        ("config", "user"),
        ("config", "reauth_confirm"),
        ("config", "reconfigure"),
        ("options", "init"),
    ):
        step_obj = data[section]["step"][step]
        assert set(step_obj["data_description"]) == set(step_obj["data"])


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


def test_brand_icons_valid_png_dimensions() -> None:
    brand_dir = COMP / "brand"
    for name, expected_size in (("icon.png", (256, 256)), ("icon@2x.png", (512, 512))):
        data = (brand_dir / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", data[16:24])
        assert (width, height) == expected_size
