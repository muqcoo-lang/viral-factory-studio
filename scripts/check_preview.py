"""Run only the portable preview checks in a disposable state directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
root = Path(__file__).resolve().parents[1]
cases = [
    'test_public_preview.py',
    'test_component_installer.py',
    'test_section1_state_publish_scheduler.py::test_health_endpoint_is_minimal_and_version_7_0_0',
    'test_section4_turkish_voice.py::test_voice_engines_separate_code_and_weight_licenses',
    'test_section4_turkish_voice.py::test_turkish_normalization_numbers_dates_abbreviations_proper_nouns_and_no_english_fallback',
    'test_section4_turkish_voice.py::test_voice_cache_key_includes_model_profile_dict_and_emotion_version',
    'test_v6_nextgen_core.py::test_orchestrator_12_states_and_single_concurrency',
    'test_v6_nextgen_core.py::test_three_studios_and_all_styles_share_single_wan22_engine',
    'test_v6_nextgen_core.py::test_performance_profiles_valid_wan22_latents',
    'test_v6_nextgen_core.py::test_character_bible_crud_and_footprint',
    'test_v71_fixes_and_cartoon.py::test_uncapped_installed_model_scanner_and_auto_heal',
    'test_v71_fixes_and_cartoon.py::test_no_silent_offline_template_fallback_when_ai_fails',
    'test_v71_fixes_and_cartoon.py::test_characterless_science_prompt_purity',
    'test_v71_fixes_and_cartoon.py::test_surgical_qc_rejects_coherent_but_offtopic_video',
]
if __name__ == '__main__':
    state = root / ".dev-state"
    state.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=state) as work:
        env = {k:v for k,v in os.environ.items() if not k.startswith('VF_') and k != 'DATABASE_URL'}
        env.update(VF_APP_ROOT=work, VF_ENV_FILE=os.devnull, VF_DATABASE_URL='sqlite:///'+(Path(work)/'qa.db').as_posix(),
                   VF_GLOBAL_PUBLISH_KILL_SWITCH='true', VF_PUBLISH_TRANSPORT='fake', VF_BLOCK_OUTBOUND_PUBLISH_NETWORK='true',
                   PYTHONPATH=os.pathsep.join([str(root), str(root/'apps/control-api'), env.get('PYTHONPATH','')]))
        result = subprocess.run([sys.executable,'-m','pytest','-q','--tb=short',*['tests/unit/'+c for c in cases]],cwd=root,env=env)
    sys.exit(result.returncode)
