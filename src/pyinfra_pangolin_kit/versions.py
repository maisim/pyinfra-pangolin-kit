"""
Pure-Python utilities for computing incremental upgrade paths across Pangolin stack
services (Pangolin, Gerbil, Traefik, Badger, CrowdSec, …).

Only plain three-segment release tags are considered. Discovery talks to Docker Hub and
the GitHub Releases API; no pyinfra imports, so the helpers are safe to call from
operation bodies and plain scripts.
"""

from __future__ import annotations

import re
from functools import total_ordering
from typing import Sequence

# ---------------------------------------------------------------------------
# Version comparison
# ---------------------------------------------------------------------------


@total_ordering
class Version:
    """
    Semver-ish version with an optional leading ``v`` prefix, compared numerically segment
    by segment.

    Non-digit characters are stripped from each dotted segment, so ``v1.2.3`` and
    ``1.2.3`` compare equal.
    """

    def __init__(self, version: str) -> None:
        self.version = version.strip()

    # ._segments strips the leading 'v' and converts each part to int
    @property
    def _segments(self) -> list[int]:
        raw = self.version.lstrip("v")
        parts = raw.split(".")
        result = []
        for p in parts:
            digits = re.sub(r"[^0-9]", "", p)
            result.append(int(digits) if digits else 0)
        return result

    @property
    def _v_prefix(self) -> bool:
        return self.version.startswith("v")

    @property
    def major(self) -> int:
        segs = self._segments
        return segs[0] if segs else 0

    @property
    def minor(self) -> int:
        segs = self._segments
        return segs[1] if len(segs) > 1 else 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._segments == other._segments

    def __lt__(self, other: Version) -> bool:
        my = self._segments
        their = other._segments
        for i in range(max(len(my), len(their))):
            a = my[i] if i < len(my) else 0
            b = their[i] if i < len(their) else 0
            if a < b:
                return True
            if a > b:
                return False
        return False

    def __hash__(self) -> int:
        return hash(tuple(self._segments))

    def __repr__(self) -> str:
        return f"Version({self.version!r})"

    def __str__(self) -> str:
        return self.version


# ---------------------------------------------------------------------------
# Upgrade path computation
# ---------------------------------------------------------------------------

# Only plain release tags are usable as image tags: variants such as
# ``ee-1.26.0``, ``postgresql-1.26.0``, ``1-amd64`` or
# ``3-windowsservercore-ltsc2025`` would either pull the wrong image or never
# upgrade. Premajor/minor aliases (``1``, ``1.26``) are excluded too.
_RELEASE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+$")


def _is_stable(tag: str) -> bool:
    """
    Return True only for a plain three-segment release tag (``1.2.3``/``v1.2.3``).
    """
    return _RELEASE_TAG_RE.match(tag) is not None


def compute_upgrade_path(
    current: str,
    available: Sequence[str],
    *,
    target: str | None = None,
) -> list[str]:
    """
    Compute the list of versions to step through when upgrading from *current*.

    The algorithm follows the Pangolin recommendation: advance one minor version
    at a time.  Example: ``1.8.0 → 1.9.0 → 1.10.0 → … → 1.17.0``.

    For each minor-version "band" (major.minor) above *current*, the latest patch
    found in *available* is kept. When *target* is given, candidates above it are
    ignored and a missing stable target is appended, so the last step is exactly
    the requested version. Missing intermediate tags are skipped: this function
    cannot invent releases the caller did not supply.

    Returns an empty list when no candidate is greater than *current*.
    """
    current_v = Version(current)
    target_v = Version(target) if target is not None else None
    target_is_stable = target is not None and _is_stable(target)

    candidates = [
        Version(v)
        for v in available
        if _is_stable(v)
        and Version(v) > current_v
        and (not target_is_stable or target_v is None or Version(v) <= target_v)
    ]
    candidates.sort()

    path: list[Version] = []
    seen_minor: set[tuple[int, int]] = set()

    for v in candidates:
        band = (v.major, v.minor)
        # Keep only the latest patch per minor band — overwrite previous entry
        if band in seen_minor:
            path = [p for p in path if (p.major, p.minor) != band]
        seen_minor.add(band)
        path.append(v)

    if target_is_stable and target_v is not None and target_v > current_v:
        # The target may be absent from `available` (the package can pin a release
        # the discovery API has not indexed yet): make it the last step, replacing
        # any lower patch in the same minor band.
        path = [p for p in path if (p.major, p.minor) != (target_v.major, target_v.minor)]
        if target_v not in path:
            path.append(target_v)

    path.sort()

    return [str(v) for v in path]


# ---------------------------------------------------------------------------
# Remote version discovery
# ---------------------------------------------------------------------------

# Known Docker Hub repositories for each service key found in docker-compose.yml
# Key format: the last segment of the image name (after the last /)
DOCKER_HUB_REPOS: dict[str, str] = {
    "pangolin": "fosrl/pangolin",
    "gerbil": "fosrl/gerbil",
    "traefik": "library/traefik",
    "crowdsec": "crowdsecurity/crowdsec",
}

# Services whose latest release is tracked on GitHub (org/repo)
GITHUB_RELEASE_REPOS: dict[str, str] = {
    "badger": "fosrl/badger",
}


def fetch_docker_hub_versions(image: str, *, timeout: float = 10.0) -> list[str]:
    """
    Return the plain three-segment release tags for *image* (e.g. ``"fosrl/pangolin"``)
    from Docker Hub, sorted oldest-first.

    Variants (``ee-``, ``postgresql-``, arch suffixes, ``-debian``) and pre-releases are
    excluded. Raises ``httpx.HTTPError`` on network failure.
    """
    import httpx

    url = f"https://hub.docker.com/v2/repositories/{image}/tags?page_size=1000&ordering=last_updated"
    tags: list[str] = []
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        while url:
            response = client.get(url)
            response.raise_for_status()
            data = response.json()
            tags.extend(obj["name"] for obj in data.get("results", []))
            url = data.get("next")

    stable = sorted([Version(t) for t in tags if _is_stable(t)])
    return [str(v) for v in stable]


def fetch_github_release_versions(repo: str, *, timeout: float = 10.0) -> list[str]:
    """
    Return all stable release tag names for *repo* (e.g. ``"fosrl/badger"``) from the
    GitHub Releases API, sorted oldest-first.

    The releases endpoint is paginated; every page is read until a short page arrives.
    GitHub rate limits apply to unauthenticated requests.

    Raises ``httpx.HTTPError`` on network failure.
    """
    import httpx

    headers = {"Accept": "application/vnd.github.v3+json"}
    tags: list[str] = []
    page = 1

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        while True:
            url = f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}"
            response = client.get(url, headers=headers)
            response.raise_for_status()
            releases = response.json()
            for release in releases:
                if not release.get("prerelease") and not release.get("draft"):
                    tag = release.get("tag_name", "")
                    if tag and _is_stable(tag):
                        tags.append(tag)
            if len(releases) < 100:
                break
            page += 1

    stable = sorted([Version(t) for t in tags])
    return [str(v) for v in stable]


def resolve_available_versions(
    service_key: str,
    image_name: str | None = None,
    *,
    timeout: float = 10.0,
) -> list[str]:
    """
    Return available versions for *service_key* (e.g. ``"pangolin"``).

    Resolution order:
    1. GitHub Releases if *service_key* is in ``GITHUB_RELEASE_REPOS``
    2. Docker Hub using ``DOCKER_HUB_REPOS`` mapping if *service_key* is known
    3. Docker Hub using *image_name* if provided (e.g. auto-detected from compose)
    4. Empty list; ``update_pangolin_stack`` then falls back to a direct jump to the
       requested target
    """
    if service_key in GITHUB_RELEASE_REPOS:
        return fetch_github_release_versions(GITHUB_RELEASE_REPOS[service_key], timeout=timeout)

    docker_image = DOCKER_HUB_REPOS.get(service_key)
    if docker_image is None and image_name:
        # Normalise image_name: strip tag, handle docker.io/ prefix
        bare = image_name.split(":")[0]
        if bare.startswith("docker.io/"):
            bare = bare[len("docker.io/") :]
        # official images: "traefik" → "library/traefik"
        if "/" not in bare:
            bare = f"library/{bare}"
        docker_image = bare

    if docker_image:
        return fetch_docker_hub_versions(docker_image, timeout=timeout)

    return []
