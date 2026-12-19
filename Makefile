# Contributors' shortcuts (docker-compose.dev.yml says what each runs). ARGS picks tests: make test-back ARGS=tests/unit
DEV = docker compose -f docker-compose.yml -f docker-compose.dev.yml

.PHONY: dev down logs test-back test-front lint-front backup

dev:
	$(DEV) up -d --build

down:
	$(DEV) down

logs:
	$(DEV) logs -f --tail=100

test-back:
	$(DEV) run --rm back-test $(or $(ARGS),tests/unit) -p no:cacheprovider

test-front:
	$(DEV) run --rm --no-deps front-test npx vitest run $(ARGS)

lint-front:
	$(DEV) run --rm --no-deps front-test npx eslint src

backup:
	./backup.sh
