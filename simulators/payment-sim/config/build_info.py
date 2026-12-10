"""Build identity of payment-sim (NFR-094). Identical copy of metro_common.build_info: payment-sim has no metro-common dependency.

The image is built with `GIT_SHA`, `BUILD_RUN_ID`, `BUILD_TIME` and `IMAGE_REF` (Dockerfile ARG -> ENV, passed by CI's
build-images job). Each service reads them through its settings object (`config/env.py`, pydantic-settings) and passes
them in; this module never reads the environment (conventions.md, Code). A value that does not have the expected format
is reported as "unknown", so a mistaken build argument can never expose free text through the public /health/version
endpoint. Local builds report "unknown".
"""

import re

UNKNOWN = "unknown"

# Docker image reference: [registry[:port]/]path[:tag][@sha256:digest], lowercase path components.
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE = rf"{_COMPONENT}(?::[0-9]{{1,5}})?(?:/{_COMPONENT})*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{{0,127}})?(?:@sha256:[0-9a-f]{{64}})?"

_REVISION = r"[0-9a-f]{7,40}"
_RUN_ID = r"[0-9]{1,20}"
_BUILT_AT = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z"


def _checked(value: str, pattern: str) -> str:
    value = value.strip()
    return value if len(value) <= 255 and re.fullmatch(pattern, value) else UNKNOWN


def build_identity(service: str, *, git_sha: str, build_run_id: str, build_time: str, image_ref: str) -> dict[str, str]:
    """{"service", "revision", "runId", "builtAt", "image"}; each build value or "unknown"."""
    return {
        "service": service,
        "revision": _checked(git_sha, _REVISION),
        "runId": _checked(build_run_id, _RUN_ID),
        "builtAt": _checked(build_time, _BUILT_AT),
        "image": _checked(image_ref, _IMAGE),
    }
