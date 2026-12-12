.PHONY: venv test up down logs loadtest-local tf-validate extension-test

venv:
	python3.12 -m venv .venv && cd services && ../.venv/bin/pip install -r requirements-dev.txt

test:
	@for svc in shared api sandbox verdict scheduler; do (cd services/$$svc && ../../.venv/bin/python -m pytest) || exit 1; done

up:
	docker compose up -d --build

down:
	docker compose down -v

logs:
	docker compose logs -f api sandbox verdict

loadtest-local:
	python3 scripts/loadtest.py --base http://localhost:8090 --target http://demo-sites/track.html \
		--count 30 --rate 5 --token local-loadtest-token

tf-validate:
	terraform fmt -check -recursive infra
	cd infra/live && terraform init -backend=false -input=false >/dev/null && terraform validate

extension-test:
	docker compose run --rm --no-deps -v "$$PWD/extension:/ext:ro" -v "$$PWD/scripts:/scripts:ro" \
	  -v "$$PWD/docs/images:/out" sandbox python3 /scripts/extension-e2e.py
