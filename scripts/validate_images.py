#!/usr/bin/env python3
"""Verify that rendered container image references resolve in their registries."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


DEFAULT_SKIP_PREFIXES = ("ghcr.io/web3-frozen/",)
RATE_LIMIT_MARKERS = ("toomanyrequests", "rate limit")


def should_skip(image: str, skip_prefixes: tuple[str, ...]) -> bool:
    return image.startswith(skip_prefixes)


def is_rate_limited(detail: str) -> bool:
    """Registry throttling is transient and must not fail manifest validation."""
    lowered = detail.lower()
    return any(marker in lowered for marker in RATE_LIMIT_MARKERS)


def resolve_digest(command: list[str], retries: int) -> tuple[bool, str]:
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            result = subprocess.run(
                command,
                text=True,
                capture_output=True,
                timeout=45,
                check=False,
            )
        except subprocess.TimeoutExpired:
            last_error = "timed out"
        else:
            if result.returncode == 0:
                return True, result.stdout.strip()
            last_error = (result.stderr or result.stdout).strip()
        if attempt < retries:
            time.sleep(attempt * 2)
    return False, last_error


def check_image(crane: str, image: str, retries: int = 3) -> tuple[str, bool, str]:
    tag, _, digest = image.partition("@")
    if tag.startswith("mcr.microsoft.com/playwright:") and digest:
        # Kubernetes pulls by digest. Compare the tag's full multi-arch index
        # before checking that the pinned image also resolves on the runner.
        ok, resolved = resolve_digest([crane, "digest", tag], retries)
        if not ok:
            return image, False, "could not verify Playwright tag index"
        if resolved != digest:
            return image, False, "Playwright tag and pinned index digest disagree"
    ok, detail = resolve_digest([crane, "digest", image, "--platform=linux/amd64"], retries)
    return image, ok, detail


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("images_file", type=Path)
    parser.add_argument("--crane", default="crane")
    parser.add_argument(
        "--skip-prefix",
        action="append",
        default=[],
        help="Additional private image prefixes to skip",
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    skip_prefixes = (
        *DEFAULT_SKIP_PREFIXES,
        *tuple(os.environ.get("IMAGE_VALIDATION_SKIP_PREFIXES", "").split(",")),
        *tuple(args.skip_prefix),
    )
    skip_prefixes = tuple(prefix for prefix in skip_prefixes if prefix)

    images = [
        line.strip()
        for line in args.images_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    checked = [image for image in images if not should_skip(image, skip_prefixes)]
    skipped = [image for image in images if should_skip(image, skip_prefixes)]

    failures: list[tuple[str, str]] = []
    rate_limited: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
        futures = {
            executor.submit(check_image, args.crane, image): image
            for image in checked
        }
        for future in as_completed(futures):
            image, ok, detail = future.result()
            if ok:
                print(f"OK   {image} -> {detail}")
            elif is_rate_limited(detail):
                print(f"WARN {image}: registry rate limit; skipped", file=sys.stderr)
                rate_limited.append((image, detail))
            else:
                print(f"FAIL {image}: {detail}", file=sys.stderr)
                failures.append((image, detail))

    print(
        f"validated={len(checked) - len(failures) - len(rate_limited)} "
        f"failed={len(failures)} rate_limited={len(rate_limited)} "
        f"skipped_private={len(skipped)}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
