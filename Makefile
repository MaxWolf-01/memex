.PHONY: test coverage check format lint typecheck install dev clean build publish release-patch release-minor release-major

test:
	uv run pytest

# TESTS on the command line names the test files to run instead, and the report then holds no threshold, since a part of the suite runs a part of the code.
coverage:
	uv run pytest --cov --cov-report=term $(if $(TESTS),$(TESTS) --cov-fail-under=0)

check: lint typecheck
	@echo "All checks passed!"

lint:
	uv run ruff check

format:
	uv run ruff format

format-check:
	uv run ruff format --check

typecheck:
	uv run ty check

fix:
	uv run ruff check --fix
	uv run ruff format

install:
	uv sync

dev:
	uv sync --group dev

clean:
	rm -rf dist/ build/ *.egg-info .pytest_cache .ruff_cache
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true

build: clean
	uv build

publish: build
	uv publish && git push && git push --tags
	@VERSION=$$(grep 'version = ' pyproject.toml | head -1 | cut -d'"' -f2) && \
		PREV_TAG=$$(git describe --tags --abbrev=0 "v$$VERSION^" 2>/dev/null || echo "") && \
		if [ -n "$$PREV_TAG" ]; then \
			NOTES=$$(git log "$$PREV_TAG..v$$VERSION" --pretty=format:"- %s" | grep -v "^- Release v"); \
		else \
			NOTES=$$(git log "v$$VERSION" --pretty=format:"- %s" | grep -v "^- Release v"); \
		fi && \
		gh release create "v$$VERSION" --title "v$$VERSION" --notes "$$NOTES"

define bump_version
	@uv run python -c 'import tomllib; s=open("pyproject.toml","r",encoding="utf-8").read(); v=tomllib.loads(s)["project"]["version"]; a,mi,pa=map(int,v.split(".")); nv=$(1); open("pyproject.toml","w",encoding="utf-8").write(s.replace(f"version = \"{v}\"", f"version = \"{nv}\"", 1)); print(f"Bumped {v} -> {nv}")'
	@VERSION=$$(grep 'version = ' pyproject.toml | head -1 | cut -d'"' -f2) && \
		git add pyproject.toml && \
		git commit -m "Release v$$VERSION" && \
		git tag -m "v$$VERSION" "v$$VERSION"
endef

release-patch: check test
	$(call bump_version,f"{a}.{mi}.{pa+1}")

release-minor: check test
	$(call bump_version,f"{a}.{mi+1}.0")

release-major: check test
	$(call bump_version,f"{a+1}.0.0")
