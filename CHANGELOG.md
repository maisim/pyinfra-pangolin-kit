# Changelog

## 0.1.0

First public release.

- Newt agent: binary installation, env/config/blueprint rendering, systemd and container runtimes,
  compose integration, and site provisioning through the Pangolin Integration API.
- Pangolin server: first install and upgrades (`pangolin_stack`, `update_pangolin_stack`), the
  four-file Docker Compose layout, Badger, and optional CrowdSec.
- Pangolin API operations: `pangolin_site`, `pangolin_domain`, `pangolin_resource`,
  `pangolin_target`, `pangolin_http_resource`, and `pangolin_blueprint`.
- Facts and version discovery for Pangolin, Newt, Badger, Docker Hub, and GitHub releases.
