"""tests/test_oc_l1_render.py - pins the shape of the scratch config that `oc_l1.py render` writes.

opencode 2.0.12 reads its OWN schema (a live proof showed a session that failed in 0.3 s with 0 tokens when the
AutoOS repo-file shape was rendered). This file pins the shape field by field: singular `provider`, the models map
keyed by the gateway model id, a flat `mcp` map, `plugins` (directories), `permission`, and no `server` block.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_oc_l1 import SECRET_ENV_VALUE, fill_example_paths, make_lane, run_main, write_cfg  # noqa: E402
from oc_l1_render import PERMISSIONS  # noqa: E402


def render(tmp, **over):
    lane = make_lane(tmp, **over)
    cfg = write_cfg(tmp, lane)
    rc, _, err = run_main(["render", "--name", "l1test", "--config", str(cfg)])
    assert rc == 0, err
    text = (tmp / "scratch" / "opencode.json").read_text(encoding="utf-8")
    return json.loads(text), text


class RenderShapeTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="oc_l1_render_")
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_top_level_keys_exact(self):
        cfg, _ = render(self.tmp)
        self.assertEqual(set(cfg), {"$schema", "model", "provider", "instructions", "mcp", "permission", "plugins",
                                    "compaction", "tool_output"})
        self.assertEqual(cfg["$schema"], "https://opencode.ai/config.json")

    def test_compaction_uses_shared_version_shape(self):
        # 2.0.12 needs the mitigation; 2.2.5 ignores the legacy fields.
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["compaction"], {"auto": True, "prune": True, "tail_turns": 4})
        self.assertEqual(cfg["tool_output"], {"max_lines": 400, "max_bytes": 16384})

    def test_sol_example_validates_and_renders_without_effort(self):
        import oc_l1
        from oc_l1_render import render as render_lane
        example = json.loads((ROOT / "configuration/oc-l1.example.json").read_text())["l1-sol-example"]
        lane = oc_l1.validate_lane(fill_example_paths(example, self.tmp), "l1-sol-example")
        self.assertEqual(lane["model"]["modelID"], "cx/gpt-6.1-sol")
        self.assertNotIn("reasoning_effort", json.dumps(example))
        lane["scratch_dir"] = str(self.tmp / "sol")
        cfg = json.loads(render_lane(lane, ROOT / "opencode.jsonc").read_text())
        self.assertEqual(cfg["model"], "omniroute/cx/gpt-6.1-sol")
        self.assertNotIn("options", cfg["provider"]["omniroute"]["models"]["cx/gpt-6.1-sol"])

    def test_model_limit_follows_the_lane_when_pinned(self):
        # Lane c (2026-10-05): a 1M leg rendered at a hardcoded 131072 is the
        # "wrongly defined token size" failure - the client compacts long
        # before the model's real window. Without a pin the safe 128k default
        # stands (the deepseek fallback catalog claims 128000).
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["placeholderprovider/PlaceholderModel"]["limit"],
                         {"context": 131072, "output": 128000})
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "gemini/gemini-3.8-flash",
            "limit": {"context": 1048576, "output": 16000}})
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["gemini/gemini-3.8-flash"]["limit"],
                         {"context": 1048576, "output": 16000})

    def test_fallback_limit_comes_from_the_registry_not_128k(self):
        # OPERATOR 2026-10-06: "there should not be a 128k deepseek fallback" -
        # the fallback leg's limit resolves from the registry model row
        # (deepseek-flash advertises 1048576), not the 128k default; a pinned
        # fallback_limit still wins.
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "gemini/gemini-3.8-flash",
            "limit": {"context": 1048576, "output": 16000},
            "fallback_key": "ds", "fallback_modelID": "ds/deepseek-flash"})
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["ds/deepseek-flash"]["limit"]["context"],
                         1048576)
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "gemini/gemini-3.8-flash",
            "fallback_key": "ds", "fallback_modelID": "ds/deepseek-flash",
            "fallback_limit": {"context": 262144, "output": 16000}})
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["ds/deepseek-flash"]["limit"]["context"],
                         262144)
        # a model with no registry row falls to the safe default
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "gemini/gemini-3.8-flash",
            "fallback_key": "x", "fallback_modelID": "nosuchprovider/NoRow"})
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["nosuchprovider/NoRow"]["limit"],
                         {"context": 131072, "output": 128000})

    def test_model_limit_clamps_to_registry_output_max(self):
        # D-2694: unpinned output limit clamps to the model's registry output_max ceiling
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "anthropic/claude-sonnet-5"})
        self.assertEqual(cfg["provider"]["omniroute"]["models"]["anthropic/claude-sonnet-5"]["limit"]["output"],
                         32768)
        # Model with ceiling > 128000 stays at default 128000 (no clamp below ceiling)
        cfg2, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "deepseek/deepseek-v4.1-flash"})
        self.assertEqual(cfg2["provider"]["omniroute"]["models"]["deepseek/deepseek-v4.1-flash"]["limit"]["output"],
                         128000)

    def test_external_directory_renders_when_pinned(self):
        # Lane c (2026-10-05): the outside-folder allowlist moves from a
        # hand-edited host overlay into the lane config.
        cfg, _ = render(self.tmp, external_directory=["/home/s/code/AutoOS-worktrees/other/**"])
        self.assertEqual(cfg["permission"]["external_directory"],
                         {"/home/s/code/AutoOS-worktrees/other/**": "allow"})

    def test_external_directory_rejects_non_strings(self):
        lane = make_lane(self.tmp, external_directory=[1, 2])
        cfg = write_cfg(self.tmp, lane)
        rc, _, err = run_main(["render", "--name", "l1test", "--config", str(cfg)])
        self.assertEqual(rc, 2)
        self.assertIn("external_directory", err)

    def test_old_repo_file_keys_are_gone(self):
        cfg, _ = render(self.tmp)
        for old in ("providers", "plugin", "server"):
            self.assertNotIn(old, cfg)
        self.assertNotIn("servers", cfg["mcp"])

    def test_provider_block(self):
        cfg, _ = render(self.tmp)
        self.assertEqual(list(cfg["provider"]), ["omniroute"])
        prov = cfg["provider"]["omniroute"]
        self.assertEqual(prov["npm"], "@ai-sdk/openai-compatible")
        opts = dict(prov["options"])
        # P1.2: spend attribution header, a plain tag (never a key value).
        hdrs = opts.pop("headers")
        self.assertEqual(list(hdrs), ["x-omniroute-session-id"])
        self.assertRegex(hdrs["x-omniroute-session-id"], r"^oc-l1-[A-Za-z0-9._-]+$")
        self.assertEqual(opts, {"baseURL": "{env:AUTOOS_OMNIROUTE_URL}/v1", "apiKey": "{env:AUTOOS_OMNIROUTE_KEY}"})

    def test_model_pin_and_models_keyed_by_gateway_id(self):
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["model"], "omniroute/placeholderprovider/PlaceholderModel")
        models = cfg["provider"]["omniroute"]["models"]
        self.assertEqual(set(models), {"placeholderprovider/PlaceholderModel", "placeholderprovider/PlaceholderFallback"})
        for entry in models.values():
            self.assertEqual(set(entry), {"name", "limit"})
            self.assertEqual(entry["limit"], {"context": 131072, "output": 128000})

    def test_display_name_from_key_else_last_path_part(self):
        cfg, _ = render(self.tmp)
        models = cfg["provider"]["omniroute"]["models"]
        self.assertEqual(models["placeholderprovider/PlaceholderModel"]["name"], "placeholder-direct-model")
        with tempfile.TemporaryDirectory(prefix="oc_l1_render2_") as td2:
            tmp2 = Path(td2)
            lane_model = {"provider": "omniroute", "key": "k", "modelID": "vendor/Some-Model-1"}
            cfg2, _ = render(tmp2, model=lane_model)
            self.assertEqual(set(cfg2["provider"]["omniroute"]["models"]), {"vendor/Some-Model-1"})

    def test_mcp_is_a_flat_map_with_the_lean_rule(self):
        cfg, _ = render(self.tmp)
        mcp = cfg["mcp"]
        self.assertEqual(set(mcp), {"serena", "graphify", "playwright", "context7", "omnigraph", "autoos-agent"})
        self.assertTrue(mcp["autoos-agent"]["enabled"])
        self.assertEqual(mcp["autoos-agent"]["type"], "local")
        for name in ("serena", "graphify", "playwright", "context7", "omnigraph"):
            self.assertFalse(mcp[name]["enabled"], name)

    def test_autoos_agent_mcp_pins_the_workers_dir(self):
        # live proof: without AUTOOS_WORKERS_DIR the MCP `ps` call hung for 600 s under opencode (git inherits the stdio pipe)
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["mcp"]["autoos-agent"]["environment"],
                         {"AUTOOS_WORKERS_DIR": str(self.tmp / "proj" / "logs" / "workers")})
        for name in ("serena", "graphify", "playwright", "context7", "omnigraph"):
            self.assertNotIn("AUTOOS_WORKERS_DIR", cfg["mcp"][name].get("environment", {}))
        with tempfile.TemporaryDirectory(prefix="oc_l1_render4_") as td4:
            cfg4, _ = render(Path(td4), workers_dir=str(Path(td4) / "w"))
            self.assertEqual(cfg4["mcp"]["autoos-agent"]["environment"]["AUTOOS_WORKERS_DIR"], str(Path(td4) / "w"))

    def test_permission_block(self):
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["permission"], {"bash": "allow", "edit": "allow", "read": "allow", "autoos-agent_*": "allow"})

    def test_lane_permission_overrides_beat_the_defaults(self):
        # D-665 (AO-L2-LAUNCH): an L2 lane renders task: deny - it may not
        # launch a nested agent session, every worker goes through the spawner.
        cfg, _ = render(self.tmp, permission={"task": "deny", "webfetch": "deny"})
        self.assertEqual(cfg["permission"]["task"], "deny")
        self.assertEqual(cfg["permission"]["webfetch"], "deny")
        self.assertEqual(cfg["permission"]["bash"], "allow")

    def test_the_rendered_L2_permission_block_denies_every_write(self):
        # Sonnet final REJECT 2026-10-08 finding 1: the renderer's default
        # `edit: allow` reached an L2 lane, and the one `task: deny` override
        # left it there - an L2 that can edit never spawns. The block an L2
        # renders is pinned here, at the renderer, from the single home in
        # tools/oc_l2.py: the file-mutating keys (edit / write / patch and its
        # alias) and the two spawn-gate spellings are denied; read and the
        # guarded shell stay allowed.
        import oc_l2
        cfg, _ = render(self.tmp, permission=dict(oc_l2.L2_PERMISSIONS))
        perm = cfg["permission"]
        for key in ("edit", "write", "patch", "apply_patch", "task", "subagent"):
            self.assertEqual(perm[key], "deny", key)
        for key in ("read", "bash"):
            self.assertEqual(perm[key], "allow", key)
        self.assertEqual(perm, dict(PERMISSIONS, **oc_l2.L2_PERMISSIONS))

    def test_an_L1_lane_still_renders_the_writable_defaults(self):
        # The L1 hole the review asks about is reported, not silently widened:
        # nothing here changes what a lane without overrides renders.
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["permission"], dict(PERMISSIONS))

    def test_bad_permission_override_refused(self):
        for bad in ({"task": "no"}, {"task": True}, "task", {"external_directory": "deny"},
                    {"TASK": "deny"}):
            lane = make_lane(self.tmp, permission=bad)
            cfg = write_cfg(self.tmp, lane)
            rc, _, err = run_main(["render", "--name", "l1test", "--config", str(cfg)])
            self.assertEqual(rc, 2, "permission=%r must be refused" % (bad,))
            self.assertIn("permission", err)

    def test_plugins_key_is_plural_and_omitted_when_empty(self):
        cfg, _ = render(self.tmp)
        self.assertEqual(cfg["plugins"], [str(self.tmp / "plugins" / "placeholder-guard.js")])
        with tempfile.TemporaryDirectory(prefix="oc_l1_render3_") as td3:
            cfg3, _ = render(Path(td3), plugins=[])
            self.assertNotIn("plugins", cfg3)
            self.assertNotIn("plugin", cfg3)

    def test_reasoning_effort_renders_on_the_primary_model_only(self):
        # OCGO-L1-FALLBACK: model.options.reasoning_effort renders as the
        # PRIMARY model's camelCase reasoningEffort option (opencode's own
        # schema; @ai-sdk/openai-compatible sends it as reasoning_effort) -
        # the fallback model entry gets nothing.
        cfg, _ = render(self.tmp, model={
            "provider": "omniroute", "key": "k", "modelID": "vendor/Some-Model-1",
            "fallback_key": "f", "fallback_modelID": "vendor/Some-Fallback-1",
            "options": {"reasoning_effort": "high"}})
        models = cfg["provider"]["omniroute"]["models"]
        self.assertEqual(models["vendor/Some-Model-1"]["options"],
                         {"reasoningEffort": "high"})
        self.assertNotIn("options", models["vendor/Some-Fallback-1"])

    def test_absent_options_renders_no_options_key_on_either_model(self):
        # OCGO-L1-FALLBACK: without model.options the rendered config is
        # byte-identical to before the option existed.
        cfg, text = render(self.tmp)
        for entry in cfg["provider"]["omniroute"]["models"].values():
            self.assertEqual(set(entry), {"name", "limit"})
        self.assertNotIn("reasoningEffort", text)

    def test_only_env_references_no_secret_values(self):
        os.environ["AUTOOS_OMNIROUTE_KEY"] = "sk-TEST-SECRET-DO-NOT-LEAK-000"
        os.environ["AUTOOS_OMNIROUTE_URL"] = "http://127.0.0.1:20128"
        try:
            _, text = render(self.tmp)
        finally:
            os.environ.pop("AUTOOS_OMNIROUTE_KEY", None)
            os.environ.pop("AUTOOS_OMNIROUTE_URL", None)
        self.assertNotIn("sk-TEST-SECRET-DO-NOT-LEAK-000", text)
        self.assertNotIn("http://127.0.0.1:20128", text)
        self.assertIn("{env:AUTOOS_OMNIROUTE_KEY}", text)


class OpenCodeGoRenderTest(unittest.TestCase):
    """An opencode-go primary pins the model and writes no key/URL (OCGO-L1-FALLBACK)."""

    GO_MODEL = {
        "provider": "opencode-go",
        "key": "Go direct model",
        "modelID": "gemini-4-argon-contributor",
    }
    GO_WITH_FALLBACK = dict(
        GO_MODEL, fallback_key="gateway fallback", fallback_modelID="glm-5.3"
    )

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="oc_l1_render_go_")
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def _render(self, model):
        return render(self.tmp, model=model)[0]

    def test_primary_pinned_to_opencode_go(self):
        cfg = self._render(dict(self.GO_MODEL))
        self.assertEqual(cfg["model"], "opencode-go/gemini-4-argon-contributor")

    def test_no_key_or_url_written_for_opencode_go(self):
        cfg = self._render(dict(self.GO_MODEL))
        provider = cfg["provider"]["opencode-go"]
        self.assertNotIn("apiKey", provider)
        self.assertNotIn("npm", provider)
        self.assertNotIn("baseURL", provider)
        self.assertNotIn("options", provider["models"]["gemini-4-argon-contributor"])

    def test_reasoning_effort_rendered_when_set(self):
        cfg = self._render(dict(self.GO_MODEL, options={"reasoning_effort": "high"}))
        opts = cfg["provider"]["opencode-go"]["models"][
            "gemini-4-argon-contributor"
        ]["options"]
        self.assertEqual(opts["reasoningEffort"], "high")

    def test_fallback_renders_omniroute_provider_block(self):
        cfg = self._render(dict(self.GO_WITH_FALLBACK))
        omni = cfg["provider"]["omniroute"]
        self.assertEqual(list(omni["models"]), ["glm-5.3"])
        self.assertEqual(omni["options"]["apiKey"], "{env:AUTOOS_OMNIROUTE_KEY}")
        self.assertEqual(omni["options"]["baseURL"], "{env:AUTOOS_OMNIROUTE_URL}/v1")
        self.assertIn("headers", omni["options"])

    def test_no_fallback_renders_no_omniroute_provider(self):
        cfg = self._render(dict(self.GO_MODEL))
        self.assertNotIn("omniroute", cfg["provider"])

    def test_never_writes_a_literal_secret(self):
        os.environ["AUTOOS_OMNIROUTE_URL"] = "http://127.0.0.1:20128"
        os.environ["AUTOOS_OMNIROUTE_KEY"] = SECRET_ENV_VALUE
        try:
            _, text = render(self.tmp, model=dict(self.GO_WITH_FALLBACK))
        finally:
            for k in ("AUTOOS_OMNIROUTE_URL", "AUTOOS_OMNIROUTE_KEY"):
                os.environ.pop(k, None)
        self.assertNotIn(SECRET_ENV_VALUE, text)
        self.assertEqual(text.count("opencode-go/"), 1)  # the pinned model only


if __name__ == "__main__":
    unittest.main()
