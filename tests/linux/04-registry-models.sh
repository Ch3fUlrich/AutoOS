# shellcheck shell=bash
# sourced by tests/run-tests.sh; shares its harness and globals
# shellcheck disable=SC2034,SC2154

# ─── Registry models (single source of truth) ─────────────────────────────
describe "registry models"

if it "registry models are valid and every id is unique"; then
    if python3 - <<'PY'
import importlib.util, json
spec = importlib.util.spec_from_file_location("autoos_registry", "tools/registry.py")
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)
doc = json.load(open("catalog/ai-registry.json", encoding="utf-8"))
models = registry.legacy_models(doc)
assert len(models) >= 18, f"expected >= 18 models, got {len(models)}"
ids = [m["id"] for m in models]
dupes = {i for i in ids if ids.count(i) > 1}
assert not dupes, f"duplicate ids: {dupes}"
for m in models:
    assert m.get("openrouter_id") or m.get("direct"), f"{m['id']}: neither openrouter_id nor direct"
    assert isinstance(m["context"], int) and isinstance(m["output"], int), f"{m['id']}: bad windows"
PY
    then pass; else fail "registry models invalid"; fi
fi

if it "the installers project every shared model instead of hardcoding"; then
    # Single-source/DRY: no model id or price may appear as a literal in the
    # installers. Everything is projected from the registry models.
    if python3 - <<'PY'
import importlib.util, json, re, sys
spec = importlib.util.spec_from_file_location("autoos_registry", "tools/registry.py")
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)
models = registry.legacy_models(json.load(open("catalog/ai-registry.json", encoding="utf-8")))
bad = []
for path in ("lib/linux/install.sh", "lib/windows/AutoOS.Install.psm1"):
    src = open(path, encoding="utf-8").read()
    for m in models:
        if m.get("openrouter_id"):
            oid = m["openrouter_id"]
            # projected via _openrouter_models()/Get-OpenRouterModelEntry, never a literal key
            if re.search(r"""['"]""" + re.escape(oid) + r"""['"]\s*[:=]""", src):
                bad.append(f"{path}: hardcoded openrouter id {oid}")
        for price_key in ("paid_input_price", "paid_output_price"):
            if price_key in m and re.search(r"\b" + re.escape(repr(m[price_key])) + r"\b", src):
                bad.append(f"{path}: hardcoded price {m[price_key]} from {m['id']}")
if bad:
    print("\n".join(bad)); sys.exit(1)
PY
    then pass; else fail "installers hardcode shared model data (see above)"; fi
fi
