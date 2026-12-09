import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import setup_toolkits as setup
import pipeline

class ToolkitsTest(unittest.TestCase):
    def test_consent_denials_make_no_changes(self):
        with patch.object(setup.sys,"argv",["setup_toolkits.py"]), patch.object(setup,"env_info",return_value=(None,Path("env"),Path("marker"))), patch.object(setup,"missing_tools",return_value=["ffmpeg"]), patch.object(setup,"model_present",return_value=False), patch.object(setup,"consent",return_value=False), patch.object(setup,"install_core") as install:
            self.assertEqual(setup.main(),0)
            install.assert_not_called()

    def test_present_dependencies_are_reused(self):
        py = Path("python")
        with patch.object(setup,"missing_tools",return_value=[]), patch.object(setup,"model_present",return_value=True), patch.object(setup,"ready_env") as prepare, patch.object(setup,"winget") as install, patch.object(setup,"run") as run:
            self.assertEqual(setup.install_core(py,Path("env"),Path("marker"),[]),py)
            prepare.assert_not_called()
            install.assert_not_called()
            run.assert_not_called()

    def test_only_missing_dependencies_installed(self):
        py = Path("python")
        with patch.object(setup,"missing_tools",return_value=[]), patch.object(setup,"model_present",return_value=False), patch.object(setup,"ready_env",return_value=py), patch.object(setup,"winget") as install, patch.object(setup,"run") as run:
            self.assertEqual(setup.install_core(None,Path("env"),Path("marker"),["ffmpeg"]),py)
            install.assert_called_once_with("ffmpeg")
            self.assertEqual(run.call_args.args[0][2],"install")

    def test_basic_clips_never_call_remote_ranker(self):
        windows=[
            {"id":1,"start":0,"end":300,"excerpt":"One complete idea."},
            {"id":2,"start":240,"end":500,"excerpt":"Overlap."},
            {"id":3,"start":500,"end":800,"excerpt":"A second idea."},
        ]
        with patch.object(pipeline,"ranking_provider",return_value="basic"), patch.object(pipeline,"sentences",return_value=[]), patch.object(pipeline,"candidate_windows",return_value=windows), patch.object(pipeline,"llm") as llm:
            picks = pipeline.rank([],30,lambda m:None)
            self.assertEqual(len(picks), 2)
            self.assertIn(3, [clip["id"] for clip in picks])
            self.assertFalse(pipeline.clips_overlap(*picks))
            llm.assert_not_called()

    def test_explicit_rank_config_takes_precedence(self):
        with patch.dict(os.environ, {"RANKING_PROVIDER":"openai", "EZPROP_DEFAULT_RANKING_PROVIDER":"basic"}):
            self.assertEqual(pipeline.ranking_provider(),"openai")

    def test_ranking_defaults_preserve_existing_project(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            with patch.object(setup,"ROOT",app), patch.object(setup,"SHARED",app/"toolkits"):
                self.assertEqual(setup.default_ranker(),"basic")
                (app/".ezprop-portable").touch()
                self.assertEqual(setup.default_ranker(),"basic")
                (app/"toolkits").mkdir()
                legacy=app/"toolkits"/"ranking-mode"
                legacy.write_text("ollama")
                self.assertEqual(setup.default_ranker(),"ollama")
                self.assertEqual(legacy.read_text(),"ollama")

    def test_legacy_extras_argument_does_not_install_or_prompt(self):
        with patch.object(setup.sys,"argv",["setup_toolkits.py","--extras"]), patch("builtins.input") as prompt, patch.object(setup,"run") as run:
            self.assertEqual(setup.main(),2)
            prompt.assert_not_called()
            run.assert_not_called()

    def test_beta_configuration_starts_with_basic_ranking(self):
        root=Path(__file__).resolve().parents[1]
        self.assertIn("RANKING_PROVIDER=basic",(root/".env.example").read_text(encoding="utf-8").splitlines())
        self.assertEqual(set(setup.TOOL_VERSIONS),{"runtime","ffmpeg"})
        with patch.dict(os.environ,clear=True):
            self.assertEqual(pipeline.ranking_provider(),"basic")
        self.assertFalse((root/"EZProp Optional Tools.cmd").exists())

if __name__ == "__main__":
    unittest.main()
