"""Build identity of payment-sim (NFR-094). Identical copy of metro_common.build_info: payment-sim has no metro-common dependency.

The image is built with `GIT_SHA`, `BUILD_RUN_ID`, `BUILD_TIME` and `IMAGE_REF` (Dockerfile ARG -> ENV, passed by CI's
build-images job). A value that does not have the expected format is reported as "unknown", so a mistaken build
argument can never expose free text through the public /health/version endpoint. Local builds report "unknown".
"""

import os
import re
from collections.abc import Mapping

UNKNOWN = "unknown"

# Docker image reference: [registry[:port]/]path[:tag][@sha256:digest], lowercase path components.
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE = rf"{_COMPONENT}(?::[0-9]{{1,5}})?(?:/{_COMPONENT})*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?(?:@sha256:[0-9a-f]{{64}})?"

# Response field -> (environment variable, accepted format).
FIELDS: dict[str, tuple[str, str]] = {
    "revision": ("GIT_SHA", r"[0-9a-f]{7,40}"),
    "runId": ("BUILD_RUN_ID", r"[0-9]{1,20}"),
    "builtAt": ("BUILD_TIME", r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z"),
    "image": ("IMAGE_REF", _IMAGE),
}


def build_identity(service: str, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """{"service", "revision", "runId", "builtAt", "image"}; each build value or "unknown"."""
    env = os.environ if environ is None else environ
    identity = {"service": service}
    for field, (variable, pattern) in FIELDS.items():
        value = env.get(variable, "").strip()
        identity[field] = value if len(value) <= 255 and re.fullmatch(pattern, value) else UNKNOWN
    return identity
