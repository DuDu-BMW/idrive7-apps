
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "mgu-repo.json"

APP_IDS = ("redline", "car_vitals", "dtc_scanner")

repo = json.loads(MANIFEST.read_text(encoding="utf-8"))
components = repo["components"]

if sorted(c["id"] for c in components) != sorted(APP_IDS):
    raise SystemExit("ERROR: Unexpected component list")

changed = False

for component in components:
    app_id = component["id"]
    app_path = ROOT / "apps" / app_id / "app.json"
    app = json.loads(app_path.read_text(encoding="utf-8"))

    if app["id"] != app_id:
        raise SystemExit("ERROR: App ID mismatch")

    old_version = component["version"]
    new_version = app["version"]

    if component["build"]["args"] != [
        "{id}", "--language", "zh-TW"
    ]:
        raise SystemExit("ERROR: zh-TW build configuration changed")

    before = json.dumps(component, sort_keys=True)

    component["version"] = new_version
    component["requires"] = app["requires"]
    component["build"]["output"] = (
        f"dist/{app_id}@{new_version}.tgz"
    )

    if before != json.dumps(component, sort_keys=True):
        changed = True

    print(f"{app_id}: {old_version} -> {new_version}")

if changed:
    if "--write" not in sys.argv:
        raise SystemExit("UPDATE REQUIRED: Run with --write")

    with MANIFEST.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(repo, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("PASS: Manifest updated")
else:
    print("PASS: All component versions are synchronized")
