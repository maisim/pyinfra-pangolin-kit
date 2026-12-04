# pyinfra-pangolin-kit

> **⚠️ ALPHA RELEASE**: This project is currently in the **Alpha** stage. The API, operation arguments, and features are subject to change at any time without backward compatibility. Do not use in production environments.

> **Packaging status**: this repository is the source of truth and is public. Install the latest
> release from PyPI; while the project is alpha, pin the version you use.

[![CI](https://github.com/maisim/pyinfra-pangolin-kit/actions/workflows/python-publish.yml/badge.svg)](https://github.com/maisim/pyinfra-pangolin-kit/actions/workflows/python-publish.yml)
[![PyPI](https://img.shields.io/pypi/v/pyinfra-pangolin-kit)](https://pypi.org/project/pyinfra-pangolin-kit/)
[![Python versions](https://img.shields.io/pypi/pyversions/pyinfra-pangolin-kit)](https://pypi.org/project/pyinfra-pangolin-kit/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

`pyinfra-pangolin-kit` provides reusable pyinfra building blocks for operating a
self-hosted [Pangolin](https://pangolin.net/) installation:

- **Newt agent (site side)**: install the binary, render its configuration and
  blueprint, run it under systemd or as a container, or add it to an existing
  Docker Compose stack.
- **Pangolin server (control plane)**: install the official four-file Docker
  Compose layout, upgrade image tags and the Badger plugin, and optionally run
  CrowdSec with its Traefik plugin and access logs.
- **Pangolin API (controller side)**: provision sites, domains, resources,
  targets and blueprints through the Pangolin Integration API.

## Execution model

The package has two kinds of side effects, and they behave differently:

- **Host convergence** is emitted as pyinfra operations. Files, packages,
  services and `docker compose` commands run on the target host when pyinfra
  executes the operation list.
- **Pangolin API calls** run in the pyinfra process (the controller). Read-only
  lookups happen while the deploy is being assembled; mutations are emitted as
  `FunctionCommand`s and execute with the operation.
- `pangolin_newt` is the exception: it creates or reads the site **during
  assembly** because it needs the returned `newtId` and secret. A `--dry` run
  can therefore still create a Pangolin site. Use it deliberately.
- `compose_newt` reads and merges the compose file during assembly; only the
  resulting file write is a pyinfra command.

## Convergence model

Server-side objects converge through the Integration API operations:
`pangolin_site`, `pangolin_domain`, `pangolin_resource`, `pangolin_target` and
the composite `pangolin_http_resource`. Callers that prefer a declarative
document can apply a YAML blueprint with `pangolin_blueprint`; site-local
resource policy normally travels in the blueprint file that Newt reapplies
continuously (`write_blueprint`).

The official `pangolin` CLI (`fosrl/cli`) is deliberately not used for
convergence. `pangolin apply blueprint` is a YAML/glob/environment wrapper
around the same `PUT /v1/org/{org}/blueprint` endpoint, with the same
server-side semantics (no pruning, positional targets, labels replaced), and
the CLI exposes no site or domain lifecycle commands, so it cannot replace the
API operations. Its value is at runtime: `pangolin up site` and
`pangolin service install site` embed Newt. The package keeps its own Newt
runtime (`ensure_newt_runtime`) rather than adding a second one.

## Scope

**In scope:**

- Newt binary installation, env/config/blueprint rendering, systemd and
  container runtimes, compose integration, API-provisioned sites.
- Pangolin server first install and upgrades: `docker-compose.yml`,
  `config/config.yml`, `config/traefik/traefik_config.yml`,
  `config/traefik/dynamic_config.yml`, Badger, optional CrowdSec.
- Pangolin API operations: `pangolin_site`, `pangolin_resource`,
  `pangolin_http_resource`, `pangolin_target`, `pangolin_domain`,
  `pangolin_blueprint`.

**Out of scope:**

- `pangctl` and business-specific naming or blueprint policy; let the calling
  layer (for example `odoo-foundry`) compute those values.
- PostgreSQL, Redis and HA compose layouts. Updates refuse any service outside
  `{pangolin, gerbil, traefik, crowdsec}`.
- Adding CrowdSec to an already-installed stack.
- Moving a resource between hostnames: the API cannot do it, and the operation
  raises instead of silently keeping the old one.
- `compose_newt` creating external Docker networks or running `docker compose`.
- Inventing release tags that the discovery APIs did not return during a
  stepwise upgrade.

## Requirements

**Controller** (where pyinfra runs):

- Python >= 3.11 and `pyinfra >= 3.11`.
- `pangolin-client` (installed as a dependency) and an HTTPS route to Docker
  Hub, GitHub Releases and the Pangolin Integration API.
- A Pangolin API URL and key for the API operations and `pangolin_newt`.

**Pangolin server host:**

- Docker Engine with the Compose plugin (`docker compose`, with a
  `docker-compose` v1 fallback).
- `python3` for the version facts, plus `curl`, `tar`, `sed`, `grep`, `date` and
  `mktemp`.
- Root or sudo access to `/opt/pangolin` (or the configured project directory).
- `logrotate` when CrowdSec is enabled, and systemd only for Newt systemd mode.

**Newt host:**

- Linux on `amd64`, `arm64`, `arm32`, `armv6` or `riscv64`; `curl`, `install`
  and `mktemp`.
- Docker for container mode, systemd for systemd mode.

## Installation

```bash
pip install pyinfra-pangolin-kit
uv add pyinfra-pangolin-kit
```

Development checkout:

```bash
uv sync --group dev
```

The package depends on `pangolin-client`, `httpx`, `jinja2`, `pyyaml` and
`ruamel.yaml`, resolved from PyPI.

## Server: first install (`pangolin_stack`)

The first run writes the four files from the official manual and starts the
stack. Values come from the arguments or from `host.data["pangolin_*"]`.

```python
from pyinfra.api import HiddenValue
from pyinfra_pangolin_kit import pangolin_stack

pangolin_stack(
    project_dir="/opt/pangolin",
    backup_dir="/srv/backups",
    base_domain="example.com",
    dashboard_domain="pangolin.example.com",
    letsencrypt_email="ops@example.com",
    server_secret=HiddenValue("<server-secret>"),  # openssl rand -hex 32
    pangolin_version="1.26.0",
    gerbil_version="1.6.0",
    traefik_version="v3.7.16",
    badger_version="v1.8.0",
    crowdsec=True,
    crowdsec_version="1.8.2",
)
```

What the deploy does:

1. Runs the Docker preflight. It fails before writing anything when Docker or
   the Compose plugin is missing.
2. Creates `config/{db,letsencrypt,traefik/logs}` and, with CrowdSec,
   `config/crowdsec/{db,acquis.d}`.
3. Renders the four core files (plus the CrowdSec files and
   `/etc/logrotate.d/pangolin-traefik` when enabled) and writes them. The
   compose template carries a `Generated by pyinfra-pangolin-kit` header.
4. Runs `docker compose pull` and `up -d`.
5. With CrowdSec and no `crowdsec_lapi_key`, generates the Traefik bouncer key
   after CrowdSec is up, writes it into `dynamic_config.yml` and restarts
   Traefik. The key is preserved on subsequent runs.
6. Polls `docker compose ps -a` until no container is stopped, restarting,
   starting or unhealthy.

The first admin is created manually in the UI with the setup token printed by
the container logs:

```bash
docker compose -f /opt/pangolin/docker-compose.yml logs pangolin
# then open https://<dashboard-domain>/auth/initial-setup
```

The official manual lives at
<https://docs.pangolin.net/self-host/manual/docker-compose>.

## Server: updates (`update_pangolin_stack`)

```python
from pyinfra_pangolin_kit import update_pangolin_stack

update_pangolin_stack(
    project_dir="/opt/pangolin",
    backup_dir="/srv/backups",
    target_versions={
        "pangolin": "1.27.0",
        "gerbil": "1.6.0",
        "traefik": "v3.7.17",
        "badger": "v1.9.0",
        "crowdsec": "1.8.2",
    },
)
```

- **Backups**: a tarball of `docker-compose.yml` and `config/` is written only
  when at least one upgrade round exists. A no-op update and a fresh install
  write none. Without `backup_dir`, the tarball lands in the project directory.
- **Stepwise**: with `stepwise=True` (default) each service walks the release
  tags it can discover, one minor band at a time. If discovery fails, or an
  intermediate tag is missing, it falls back to a direct jump to the target.
  `stepwise=False` jumps directly.
- **Compose is re-rendered**: the template is the source of truth, so manual
  edits to `docker-compose.yml` are lost on update. The generated header says
  so.
- **Managed services**: a compose file containing anything outside
  `{pangolin, gerbil, traefik, crowdsec}` fails with `OperationError` rather
  than silently dropping the extra service.
- **Preserved**: `config/config.yml`, `config/db/`, `config/letsencrypt/` and an
  existing CrowdSec bouncer key are never overwritten. The Badger `version:` in
  `config/traefik/traefik_config.yml` is updated in place.
- `latest` tags are skipped: no upgrade path can be computed for a floating tag.

`pangolin_stack` reuses `update_pangolin_stack` on an already-installed host,
but only with explicitly requested versions. The package defaults are for a
fresh install; they never silently bump an existing stack.

## CrowdSec

CrowdSec is enabled on a fresh install by `crowdsec=True`, or by setting
`pangolin_crowdsec_version` alone. It writes:

- the `crowdsec` service in `docker-compose.yml`, publishing port `6060`;
- the Traefik plugin, JSON access logs and `crowdsec@file` middleware;
- `config/crowdsec/profiles.yaml`,
  `config/crowdsec/acquis.d/traefik.yaml` and
  `config/crowdsec/acquis.d/appsec.yaml`;
- `/etc/logrotate.d/pangolin-traefik`.

The image, GID `1000`, collections/parsers, port, AppSec host and limits, trust
ranges and the plugin version are fixed in the templates. `pangolin_crowdsec`
and `pangolin_crowdsec_lapi_key` are fresh-install only: an existing stack does
not gain CrowdSec, and an existing bouncer key is never regenerated. Port `6060`
is published on all interfaces; review that before exposing the host.

## Newt agent

### `ensure_newt_runtime`

```python
from pyinfra.api import HiddenValue
from pyinfra_pangolin_kit import ensure_newt_runtime

ensure_newt_runtime(
    pangolin_endpoint="wss://pangolin.example.com/tunnel",
    newt_id="site-123",
    newt_secret=HiddenValue("<newt-secret>"),
    newt_mode="container",
    newt_networks=["app_default"],
    newt_workdir="/etc/newt/acme-dev",
    newt_env_path="/etc/newt/acme-dev/newt.env",
    newt_config_path="/etc/newt/acme-dev/config.json",
    newt_blueprint_path="/etc/newt/acme-dev/blueprint.yaml",
    newt_compose_path="/etc/newt/acme-dev/docker-compose.yml",
    newt_binary_state_dir="/var/lib/newt/acme-dev",
    blueprint_contents="public-resources: {}\nprivate-resources: {}\n",
)
```

- All `newt_*` settings can be passed as arguments or through `host.data`; an
  explicit argument wins, then `host.data`, then the package default.
- Container mode requires at least one of `newt_networks` or
  `newt_docker_socket`. Missing external networks are created before the
  container starts.
- Systemd mode installs the Newt binary and writes a systemd unit.
- `newt_workdir` is the managed directory; it does **not** move
  `newt_env_path`, `newt_config_path` or `newt_blueprint_path`, which keep their
  own defaults unless set.
- `newt_version` is the binary version in systemd mode and the image tag in
  container mode.

### `pangolin_newt`

`pangolin_newt` looks a site up by display name, creates it if missing, then
delegates the host work to `ensure_newt_runtime`.

```python
from pyinfra.api import HiddenValue
from pyinfra_pangolin_kit import pangolin_newt

pangolin_newt(
    pangolin_endpoint="wss://pangolin.example.com/tunnel",
    pangolin_api_url="https://pangolin.example.com/api/v1",
    pangolin_api_key=HiddenValue("<api-key>"),
    org_id="acme",
    site_name="acme-dev",
    newt_mode="systemd",
    blueprint_contents="public-resources: {}\nprivate-resources: {}\n",
)
```

- `nice_id` is accepted but **not persisted**: the Pangolin API generates the
  site niceId. The lookup is by `site_name`.
- An existing site's secret is not returned by the API. The deploy reads it from
  `newt_config_path` (resolved through `host.data`) and raises
  `OperationError` when it cannot recover one, rather than recreating the site
  and orphaning its targets and resources.
- `present=False` removes the env/config/blueprint/workdir and, depending on
  the mode, the unit or compose file. The installed binary and
  `/var/lib/newt/...` state directory are kept.

### `compose_newt`

`compose_newt` adds the Newt service to an existing `docker-compose.yml`. It
preserves comments, anchors and key order through `ruamel.yaml`.

```python
from pyinfra.api import HiddenValue
from pyinfra_pangolin_kit import compose_newt

compose_newt(
    "/srv/immich/docker-compose.yml",
    pangolin_endpoint="wss://pangolin.example.com/tunnel",
    newt_id="site-123",
    newt_secret=HiddenValue("<newt-secret>"),
    newt_networks=["immich_default"],
)
```

- An existing service with the same container name is overwritten.
- `newt_networks` are declared `external: true`; unlike `ensure_newt_runtime`,
  `compose_newt` does **not** create them.
- `newt_target_network` creates a network inside the compose file and attaches
  the listed `newt_target_services`; an unknown service name fails.
- `newt_enforce_network_validation` only has an effect when a Docker socket is
  configured.
- A bare socket path is normalized to `unix://...`; only `unix://` produces a
  container mount. `tcp://...` is passed through the env file but not mounted.
- The env, config and blueprint files are written under `newt_workdir` (modes
  0600/0640), but the operation does **not** run `docker compose`. The owning
  stack converges it.

### Other Newt helpers

- `write_blueprint(dest=..., blueprint_contents=.../blueprint_src=...)` writes
  the local blueprint (mode 0640).
- `install_newt_binary(version=..., binary_path=..., state_dir=...)` installs
  the binary and returns its path.
- `fix_newt_permissions(config=None, **kwargs)` creates the managed directories.

## Pangolin API operations

The API operations need `api_url`, `api_key`, `org_id` and a key with the
relevant actions. Pass secrets as `HiddenValue`; use `unmask` to unwrap one.

| Operation | Lookup key and limits |
| --- | --- |
| `pangolin_site` | display name (first 100 sites). `nice_id` is accepted but not sent. `present=False` deletes the site. |
| `pangolin_resource` | `nice_id` hint, then the full domain (resolved from `domain_id`), then display name + subdomain. `present=False` deletes the found resource. |
| `pangolin_http_resource` | domain by `base_domain`, site by `site_name`, then resource by full domain/name. Creates the resource and its target. A subdomain change raises rather than moving it. `present=False` deletes the target then the resource. |
| `pangolin_target` | identity `(site_id, ip, port)`. `method` is create-only: changing it is not reconciled. `present=False` removes the first match. |
| `pangolin_domain` | `base_domain`. `type` is create-only. `present=False` deletes it. |
| `pangolin_blueprint` | translates target `site` names to niceIds and skips resources whose `full-domain` already exists. Empty blueprints are not sent. |

**Destructive change:** `pangolin_resource(present=False)` and
`pangolin_http_resource(present=False)` now find resources by full domain, so
they delete resources created by earlier versions that a niceId lookup missed.
Review teardown runs before upgrading.

## Configuration contract

Precedence is: explicit argument, then `host.data[key]`, then the package
default.

**Server:**

| Key | Argument | Consumed by | `host.data` honoured |
| --- | --- | --- | --- |
| `pangolin_project_dir` | `project_dir` | `pangolin_stack`, `update_pangolin_stack` | yes |
| `pangolin_backup_dir` | `backup_dir` | `pangolin_stack`, `update_pangolin_stack` | yes |
| `pangolin_base_domain` | `base_domain` | `pangolin_stack` (fresh install) | yes |
| `pangolin_dashboard_domain` | `dashboard_domain` | `pangolin_stack` (fresh install) | yes |
| `pangolin_letsencrypt_email` | `letsencrypt_email` | `pangolin_stack` (fresh install) | yes |
| `pangolin_server_secret` | `server_secret` | `pangolin_stack` (fresh install) | yes |
| `pangolin_version` | `pangolin_version` | `pangolin_stack` (explicit upgrade) | yes |
| `pangolin_gerbil_version` | `gerbil_version` | `pangolin_stack` (explicit upgrade) | yes |
| `pangolin_traefik_version` | `traefik_version` | `pangolin_stack` (explicit upgrade) | yes |
| `pangolin_badger_version` | `badger_version` | `pangolin_stack` (explicit upgrade) | yes |
| `pangolin_crowdsec` | `crowdsec` | `pangolin_stack` (fresh install) | yes |
| `pangolin_crowdsec_version` | `crowdsec_version` | `pangolin_stack` (fresh install) | yes |
| `pangolin_crowdsec_lapi_key` | `crowdsec_lapi_key` | `pangolin_stack` (fresh install) | yes |

`update_pangolin_stack` only reads `pangolin_project_dir`/`pangolin_backup_dir`
from `host.data`; versions must be passed explicitly in `target_versions`.

**Newt:**

| Argument / `host.data` key | Consumed by |
| --- | --- |
| `pangolin_endpoint` | `ensure_newt_runtime`, `pangolin_newt` |
| `newt_id`, `newt_secret` | `ensure_newt_runtime`, `pangolin_newt` |
| `newt_mode`, `newt_version` | both |
| `newt_binary_path`, `newt_env_path`, `newt_config_path`, `newt_blueprint_path`, `newt_compose_path` | both |
| `newt_container_name`, `newt_workdir`, `newt_service_name`, `newt_binary_state_dir` | both |
| `newt_log_level`, `newt_docker_socket`, `newt_enforce_network_validation`, `newt_health_file`, `newt_updown_script`, `newt_networks` | both |

`compose_newt` accepts only keyword arguments; it does not read `host.data`.

Example inventory data:

```python
host.data.update(
    {
        "pangolin_project_dir": "/opt/pangolin",
        "pangolin_base_domain": "example.com",
        "pangolin_dashboard_domain": "pangolin.example.com",
        "pangolin_letsencrypt_email": "ops@example.com",
        "newt_mode": "systemd",
        "newt_workdir": "/etc/newt/acme-dev",
    }
)
```

## Secrets and `HiddenValue`

`newt_secret`, `pangolin_api_key`, `server_secret` and `crowdsec_lapi_key`
accept a `HiddenValue`. The package unmasks it internally and keeps it out of
pyinfra's operation arguments and command reprs. `unmask` is exported from the
package root for callers that need the real value in their own code.

`HiddenValue` does not protect data at rest: the secret is still written to the
target host. `config/config.yml` is written mode 0640, Newt env/config files
mode 0600, and `config/traefik/dynamic_config.yml` (which contains the CrowdSec
bouncer key) mode 0644 by the template. Do not pass a `HiddenValue` to a
renderer; unmask it first.

## Security defaults

The templates inherit the official manual's defaults. Review them before
exposing a server:

- A Docker socket mounted into Newt is root-equivalent on the host.
- Traefik enables `api.insecure: true` and `serversTransport.insecureSkipVerify:
  true`.
- Telemetry uses `anonymous_usage: true`.
- Pangolin sets `allow_raw_resources: true`.
- CrowdSec publishes `6060` on all interfaces and trusts `0.0.0.0/0` for
  forwarded headers.
- Gerbil ports, Pangolin log level/flags/CORS, Traefik entrypoints and ACME, and
  CrowdSec GID/collections/trust ranges are hardcoded in the templates.

The compose file is re-rendered on update, so compose changes must go into the
template. `config/config.yml` and the Traefik configs are only written on a
fresh install; editing them on a host is preserved.

## Rendering helpers

For callers that need the text without running pyinfra:

- `render_compose(...)` renders `docker-compose.yml`; it raises `ValueError`
  when `crowdsec=True` without a `crowdsec_version`.
- `render_config_files(...)` returns the four core config paths (plus the
  CrowdSec files) keyed relative to the project directory.
- `render_newt_env`, `render_newt_config_json`, `render_newt_systemd_unit`,
  `render_newt_service_yaml` and `render_newt_compose_yaml` render the Newt
  files. `render_newt_config_json` returns the secret in plaintext; the caller
  is responsible for writing it mode 0600.
- `NewtRuntimeConfig` is the frozen dataclass those renderers consume.
  `DEFAULTS` is the fallback map in `deploy.py`.

## Modules

**Newt agent:**

- `pyinfra_pangolin_kit.deploy` — `ensure_newt_runtime`, `pangolin_newt`,
  `ensure_newt_systemd_service`, `ensure_newt_container_service`,
  `install_newt_binary`, `fix_newt_permissions`, `write_blueprint`, `DEFAULTS`
  and the `_build_*` helpers (private).
- `pyinfra_pangolin_kit.operations` — `newt_binary`, `compose_newt`,
  `pangolin_site`, `pangolin_resource`, `pangolin_http_resource`,
  `pangolin_target`, `pangolin_domain`, `pangolin_blueprint`.
- `pyinfra_pangolin_kit.compose` — round-trip compose helpers
  (`load_compose`, `merge_newt`, `dump_compose`).
- `pyinfra_pangolin_kit.renderers` — pure Newt renderers.
- `pyinfra_pangolin_kit.models` — `NewtRuntimeConfig`, defaults, `unmask`.

**Server:**

- `pyinfra_pangolin_kit.facts` — `NewtVersion`, `PangolinComposeVersions`,
  `PangolinBadgerVersion`.
- `pyinfra_pangolin_kit.server` — `pangolin_stack`, `update_pangolin_stack`
  (both `@operation`), `render_compose`, `render_config_files`.
- `pyinfra_pangolin_kit.versions` — `Version`, `compute_upgrade_path`,
  `fetch_docker_hub_versions`, `fetch_github_release_versions`,
  `resolve_available_versions`.

`pyinfra_pangolin_kit.newt` is a compatibility facade re-exporting the public
surface. Private `_build_*` helpers are not exported from the package root;
import them from `deploy`/`operations` when needed.

## Development

```bash
uv sync --group dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run prek run --all-files
uv build
```

CI publishes a `.dev<CI_PIPELINE_IID>` prerelease from the default branch and
literal versions from tags.

## License

MIT. See [LICENSE](LICENSE).
