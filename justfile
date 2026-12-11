set dotenv-load

pypi_url := "https://upload.pypi.org/legacy/"
test_pypi_url := "https://test.pypi.org/legacy/"

default:
    @just --list
ty:
    uv run ty check
ruff *args:
    uv run ruff check . {{ args }}
test *args:
    uv run pytest {{ args }}
lint: ty ruff
check: lint test
build: check
    uv build --clear
bump *args:
    uv run bump-my-version bump {{ args }}
publish *args:
    UV_PUBLISH_TOKEN="${PYPI_TOKEN:-}" uv publish --publish-url {{ pypi_url }} {{ args }}
publish-test *args:
    UV_PUBLISH_TOKEN="${TEST_PYPI_TOKEN:-}" uv publish --publish-url {{ test_pypi_url }} {{ args }}
