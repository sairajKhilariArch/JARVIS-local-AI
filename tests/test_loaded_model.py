"""
Loaded-model tests.

These use a fake LM Studio HTTP opener and a fake Qt window. They never
contact LM Studio and never open a real window.
"""

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.llm_providers import LMSTUDIO, FREELLMAPI, probe_active_provider
from app.model_commands import (
    LMStudioStatus,
    ModelController,
    adopt_loaded_model,
)
from app.ui.services import probe_lmstudio
from config.settings import Settings


ROWS = [
    {
        "id": "granite-4.2-8b",
        "state": "not-loaded",
        "type": "llm",
        "capabilities": ["tool_use"],
    },
    {
        "id": "huihui-qwen3.5-9b-abliterated",
        "state": "loaded",
        "type": "llm",
        "capabilities": ["tool_use"],
    },
    {
        "id": "text-embedding-nomic-embed-text-v1.5",
        "state": "loaded",
        "type": "embeddings",
        "capabilities": ["embeddings"],
    },
]


def fake_opener(responses):
    """Opener for a dict of URL suffix -> payload or exception."""

    calls = []

    def opener(url, timeout=None):
        calls.append(url)

        for suffix, payload in responses.items():
            if url.endswith(suffix):
                if isinstance(payload, Exception):
                    raise payload

                body = json.dumps({"data": payload}).encode("utf-8")

                class Response:
                    def __enter__(self):
                        return io.BytesIO(body)

                    def __exit__(self, *args):
                        return False

                return Response()

        raise OSError("no route")

    opener.calls = calls

    return opener


class LMStudioStatusTests(unittest.TestCase):

    def test_details_use_loaded_state_and_skip_embedding_models(self):
        opener = fake_opener({"/api/v0/models": ROWS})
        status = LMStudioStatus(
            opener=opener, base_url="http://localhost:1234/v1"
        )

        models, loaded, error = status.details()

        self.assertEqual(error, "")
        self.assertEqual(models, [
            "granite-4.2-8b",
            "huihui-qwen3.5-9b-abliterated",
            "text-embedding-nomic-embed-text-v1.5",
        ])
        self.assertEqual(loaded, ["huihui-qwen3.5-9b-abliterated"])
        self.assertEqual(
            opener.calls, ["http://localhost:1234/api/v0/models"]
        )
        self.assertEqual(status.models(), (models, ""))
        self.assertEqual(
            status.loaded_models(), (["huihui-qwen3.5-9b-abliterated"], "")
        )

    def test_fallback_to_v1_models_has_unknown_loaded_state(self):
        opener = fake_opener({
            "/api/v0/models": OSError("no api"),
            "/models": [
                {"id": "granite-4.2-8b"},
                {"id": "model-b"},
            ],
        })
        status = LMStudioStatus(
            opener=opener, base_url="http://localhost:1234/v1"
        )

        models, loaded, error = status.details()

        self.assertEqual(error, "")
        self.assertEqual(models, ["granite-4.2-8b", "model-b"])
        self.assertIsNone(loaded)
        self.assertEqual(
            opener.calls,
            [
                "http://localhost:1234/api/v0/models",
                "http://localhost:1234/v1/models",
            ],
        )

    def test_no_loaded_model_is_an_empty_list_not_unknown(self):
        opener = fake_opener({"/api/v0/models": [
            {"id": "granite-4.2-8b", "state": "not-loaded", "type": "llm"},
        ]})
        status = LMStudioStatus(
            opener=opener, base_url="http://localhost:1234/v1"
        )

        models, loaded, error = status.details()

        self.assertEqual(models, ["granite-4.2-8b"])
        self.assertEqual(loaded, [])
        self.assertEqual(error, "")

    def test_unreachable_server_is_reported(self):
        opener = fake_opener({})
        status = LMStudioStatus(
            opener=opener, base_url="http://localhost:1234/v1"
        )

        models, loaded, error = status.details()

        self.assertEqual(models, [])
        self.assertIsNone(loaded)
        self.assertIn("could not reach LM Studio", error)


class AdoptLoadedModelTests(unittest.TestCase):

    def setUp(self):
        original = (
            Settings.LLM_MODEL,
            Settings.LM_STUDIO_MODEL,
            Settings.LLM_PROVIDER,
        )
        self.addCleanup(self._restore, original)
        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"

    @staticmethod
    def _restore(values):
        Settings.LLM_MODEL, Settings.LM_STUDIO_MODEL, Settings.LLM_PROVIDER = (
            values
        )

    def test_adopts_loaded_model_when_configured_one_is_not_loaded(self):
        chosen = adopt_loaded_model(["huihui-qwen3.5-9b-abliterated"])

        self.assertEqual(chosen, "huihui-qwen3.5-9b-abliterated")
        self.assertEqual(
            Settings.LLM_MODEL, "huihui-qwen3.5-9b-abliterated"
        )
        self.assertEqual(
            Settings.LM_STUDIO_MODEL, "huihui-qwen3.5-9b-abliterated"
        )

    def test_keeps_configured_model_when_it_is_loaded(self):
        chosen = adopt_loaded_model(["granite-4.2-8b", "model-b"])

        self.assertEqual(chosen, "")
        self.assertEqual(Settings.LLM_MODEL, "granite-4.2-8b")

    def test_unknown_or_empty_loaded_list_changes_nothing(self):
        self.assertEqual(adopt_loaded_model(None), "")
        self.assertEqual(adopt_loaded_model([]), "")
        self.assertEqual(Settings.LLM_MODEL, "granite-4.2-8b")

    def test_freellmapi_provider_is_not_changed(self):
        Settings.LLM_PROVIDER = FREELLMAPI
        Settings.LLM_MODEL = "model-b"

        chosen = adopt_loaded_model(["huihui-qwen3.5-9b-abliterated"])

        self.assertEqual(chosen, "")
        self.assertEqual(Settings.LLM_MODEL, "model-b")

    def test_prefs_can_be_updated_when_given(self):
        class Prefs:
            def __init__(self):
                self.values = {}

            def set(self, key, value):
                self.values[key] = value

        prefs = Prefs()
        chosen = adopt_loaded_model(["model-b"], prefs=prefs)

        self.assertEqual(chosen, "model-b")
        self.assertEqual(prefs.values, {"model": "model-b"})


class ModelControllerLoadedTests(unittest.TestCase):

    def setUp(self):
        original = (
            Settings.LLM_MODEL,
            Settings.LM_STUDIO_MODEL,
            Settings.LLM_PROVIDER,
        )
        self.addCleanup(self._restore, original)
        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"

    @staticmethod
    def _restore(values):
        Settings.LLM_MODEL, Settings.LM_STUDIO_MODEL, Settings.LLM_PROVIDER = (
            values
        )

    def test_reply_reports_the_loaded_model_and_switches_to_it(self):
        status = LMStudioStatus(
            opener=fake_opener({"/api/v0/models": ROWS}),
            base_url="http://localhost:1234/v1",
        )
        controller = ModelController(status=status)

        reply = controller.handle("Which model are you using?")

        self.assertIn("configured model is 'granite-4.2-8b'", reply)
        self.assertIn(
            "model loaded in LM Studio is "
            "'huihui-qwen3.5-9b-abliterated'",
            reply,
        )
        self.assertIn("is not loaded right now", reply)
        self.assertIn("I am using 'huihui-qwen3.5-9b-abliterated'", reply)
        self.assertEqual(
            Settings.LLM_MODEL, "huihui-qwen3.5-9b-abliterated"
        )


class ProbeLoadedModelTests(unittest.TestCase):

    def setUp(self):
        original = (
            Settings.LLM_MODEL,
            Settings.LM_STUDIO_MODEL,
            Settings.LLM_PROVIDER,
        )
        self.addCleanup(self._restore, original)
        Settings.LLM_PROVIDER = LMSTUDIO
        Settings.LLM_MODEL = "granite-4.2-8b"
        Settings.LM_STUDIO_MODEL = "granite-4.2-8b"

    @staticmethod
    def _restore(values):
        Settings.LLM_MODEL, Settings.LM_STUDIO_MODEL, Settings.LLM_PROVIDER = (
            values
        )

    def test_probe_selects_and_reports_the_loaded_model(self):
        models = ["granite-4.2-8b", "huihui-qwen3.5-9b-abliterated"]

        with patch.object(
            LMStudioStatus,
            "details",
            return_value=(models, ["huihui-qwen3.5-9b-abliterated"], ""),
        ):
            probe = probe_active_provider()

        self.assertEqual(probe.provider, LMSTUDIO)
        self.assertEqual(probe.state, "connected")
        self.assertEqual(
            probe.selected_model, "huihui-qwen3.5-9b-abliterated"
        )
        self.assertEqual(
            probe.loaded_models, ["huihui-qwen3.5-9b-abliterated"]
        )
        self.assertEqual(
            Settings.LLM_MODEL, "huihui-qwen3.5-9b-abliterated"
        )

    def test_probe_with_no_loaded_model_keeps_configured_choice(self):
        with patch.object(
            LMStudioStatus,
            "details",
            return_value=(["granite-4.2-8b"], [], ""),
        ):
            probe = probe_active_provider()

        self.assertEqual(probe.state, "connected")
        self.assertTrue(probe.model_available)
        self.assertEqual(probe.loaded_models, [])
        self.assertEqual(Settings.LLM_MODEL, "granite-4.2-8b")

    def test_ui_probe_adopts_the_loaded_model(self):
        models = ["granite-4.2-8b", "huihui-qwen3.5-9b-abliterated"]

        with patch.object(
            LMStudioStatus,
            "details",
            return_value=(models, ["huihui-qwen3.5-9b-abliterated"], ""),
        ):
            result = probe_lmstudio()

        self.assertEqual(result, (models, ""))
        self.assertEqual(
            Settings.LLM_MODEL, "huihui-qwen3.5-9b-abliterated"
        )
        self.assertEqual(
            Settings.LM_STUDIO_MODEL, "huihui-qwen3.5-9b-abliterated"
        )


if __name__ == "__main__":
    unittest.main()
