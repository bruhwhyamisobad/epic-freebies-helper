from settings import EpicSettings


def test_glm_provider_without_keys_does_not_raise_misleading_gemini_validation_error(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "glm")
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = EpicSettings(_env_file=None)

    assert cfg.LLM_PROVIDER == "glm"
    assert cfg.GLM_API_KEY is None
    assert cfg.GEMINI_API_KEY is None
    assert cfg.llm_configuration_error is not None
    assert "LLM_PROVIDER=glm" in cfg.llm_configuration_error
    assert "GLM_API_KEY" in cfg.llm_configuration_error
    assert "Secrets (not Variables)" in cfg.llm_configuration_error


def test_glm_provider_with_glm_key_bridges_gemini_field_cleanly(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "glm")
    monkeypatch.setenv("GLM_API_KEY", "fake-glm-key-123")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    cfg = EpicSettings(_env_file=None)

    assert cfg.LLM_PROVIDER == "glm"
    assert cfg.llm_configuration_error is None
    assert cfg.GLM_API_KEY is not None
    assert cfg.GEMINI_API_KEY is not None
    assert cfg.GEMINI_API_KEY.get_secret_value() == "fake-glm-key-123"


def test_gemini_provider_without_key_reports_clear_gemini_configuration_error(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = EpicSettings(_env_file=None)

    assert cfg.LLM_PROVIDER == "gemini"
    assert cfg.llm_configuration_error is not None
    assert "LLM_PROVIDER=gemini" in cfg.llm_configuration_error
    assert "GEMINI_API_KEY" in cfg.llm_configuration_error



def test_browser_video_recording_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("RECORD_VIDEO", raising=False)

    cfg = EpicSettings(_env_file=None)

    assert cfg.RECORD_VIDEO is False



def test_gemini_provider_defaults_to_current_ga_multimodal_model(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    for name in (
        "GLM_API_KEY",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "CHALLENGE_CLASSIFIER_MODEL",
        "IMAGE_CLASSIFIER_MODEL",
        "SPATIAL_POINT_REASONER_MODEL",
        "SPATIAL_PATH_REASONER_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    cfg = EpicSettings(_env_file=None)

    assert cfg.LLM_PROVIDER == "gemini"
    assert cfg.GEMINI_MODEL == "gemini-3.8-flash"
    assert cfg.CHALLENGE_CLASSIFIER_MODEL == "gemini-3.8-flash"
    assert cfg.IMAGE_CLASSIFIER_MODEL == "gemini-3.8-flash"
    assert cfg.SPATIAL_POINT_REASONER_MODEL == "gemini-3.8-flash"
    assert cfg.SPATIAL_PATH_REASONER_MODEL == "gemini-3.8-flash"



def test_artifact_retention_defaults_to_thirty_days(monkeypatch):
    monkeypatch.delenv("RECORD_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("RUNTIME_RETENTION_DAYS", raising=False)

    cfg = EpicSettings(_env_file=None)

    assert cfg.RECORD_RETENTION_DAYS == 30
    assert cfg.RUNTIME_RETENTION_DAYS == 30


def test_artifact_retention_can_be_disabled(monkeypatch):
    monkeypatch.setenv("RECORD_RETENTION_DAYS", "0")
    monkeypatch.setenv("RUNTIME_RETENTION_DAYS", "0")

    cfg = EpicSettings(_env_file=None)

    assert cfg.RECORD_RETENTION_DAYS == 0
    assert cfg.RUNTIME_RETENTION_DAYS == 0
