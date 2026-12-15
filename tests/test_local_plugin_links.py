#!/usr/bin/env python3
import json
import tempfile
from pathlib import Path
from custom_projects import discover_local_plugin_links

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    folder = root / "opencreator_power_manager"
    folder.mkdir()
    (folder / "opencreator-plugin.json").write_text(json.dumps({
        "id": "opencreator_power_manager",
        "name": "OpenCreator Power Manager",
        "open_link": "http://opencreatorsbc.local:8890/"
    }), encoding="utf-8")
    no_link = root / "plugin_without_webui"
    no_link.mkdir()
    (no_link / "opencreator-plugin.json").write_text(
        json.dumps({"id": "plugin_without_webui", "name": "No Web UI"}),
        encoding="utf-8"
    )
    result = discover_local_plugin_links(root)
    assert len(result) == 1 and result[0]["id"] == "opencreator_power_manager", result
    assert result[0]["open_link"] == "http://opencreatorsbc.local:8890/"
    assert result[0]["source"] == "local"
print("local opencreator-plugin.json discovery: PASS")
