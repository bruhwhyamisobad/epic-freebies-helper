from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_docker_compose_builds_this_repository_source():
    compose = (ROOT / "docker" / "docker-compose.yaml").read_text(encoding="utf-8")

    assert "image: epic-freebies-helper:local" in compose
    assert "context: .." in compose
    assert "dockerfile: docker/Dockerfile" in compose
    assert "env_file:" in compose
    assert "- .env" in compose
    assert "restart: unless-stopped" in compose
    assert "ghcr.io/ronchy2000/epic-freebies-helper:latest" not in compose
    assert (ROOT / "docker" / "Dockerfile").is_file()


def test_docker_build_context_excludes_persistent_private_runtime_data():
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "app/volumes/" in dockerignore.splitlines()


def test_docker_start_script_rebuilds_without_pulling_upstream_image():
    start_script = (ROOT / "docker" / "start.sh").read_text(encoding="utf-8")

    assert 'cd "$SCRIPT_DIR"' in start_script
    assert "docker compose up -d --build --force-recreate" in start_script
    assert "docker compose pull" not in start_script
