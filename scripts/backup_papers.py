#!/usr/bin/env python3
"""Copy every paper file that is new in Tigris to the backup bucket at Cloudflare R2.

Runs every night from .github/workflows/paper-backup.yml. Papers never change after
upload, so the backup only adds files. It never deletes or replaces a file in R2. A file
that is gone from Tigris stays in R2 and is listed in the run's output.
"""

import asyncio
from dataclasses import dataclass, field
import hashlib
import mimetypes
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.storage.backend import StorageBackend  # noqa: E402
from app.storage.tigris import TigrisStorage  # noqa: E402

REQUIRED_SETTINGS = (
    "TIGRIS_BUCKET",
    "TIGRIS_ENDPOINT",
    "TIGRIS_ACCESS_KEY_ID",
    "TIGRIS_SECRET_ACCESS_KEY",
    "R2_BUCKET",
    "R2_ENDPOINT",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
)


class BackupError(Exception):
    pass


@dataclass
class BackupResult:
    copied: list[str] = field(default_factory=list)
    missing_from_tigris: list[str] = field(default_factory=list)


def _content_type(key: str) -> str:
    guessed, _ = mimetypes.guess_type(key)
    return guessed or "application/octet-stream"


async def back_up(tigris: StorageBackend, r2: StorageBackend) -> BackupResult:
    in_tigris = set(await tigris.list_prefix(""))
    in_r2 = set(await r2.list_prefix(""))
    result = BackupResult(missing_from_tigris=sorted(in_r2 - in_tigris))

    for key in sorted(in_tigris - in_r2):
        data = await tigris.get(key)
        await r2.put(key, data, content_type=_content_type(key))
        stored = await r2.get(key)
        if hashlib.sha256(stored).digest() != hashlib.sha256(data).digest():
            raise BackupError(f"The backup of {key} differs from the file in Tigris")
        result.copied.append(key)

    return result


def storages_from_environment() -> tuple[TigrisStorage, TigrisStorage]:
    missing = [name for name in REQUIRED_SETTINGS if not os.environ.get(name)]
    if missing:
        sys.exit("Missing settings: " + ", ".join(missing))

    def bucket(prefix: str) -> TigrisStorage:
        # TigrisStorage speaks the S3 protocol, which R2 also uses.
        return TigrisStorage(
            bucket_name=os.environ[f"{prefix}_BUCKET"],
            endpoint_url=os.environ[f"{prefix}_ENDPOINT"],
            aws_access_key_id=os.environ[f"{prefix}_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ[f"{prefix}_SECRET_ACCESS_KEY"],
        )

    return bucket("TIGRIS"), bucket("R2")


def main() -> None:
    tigris, r2 = storages_from_environment()
    result = asyncio.run(back_up(tigris, r2))

    lines = [f"Copied {len(result.copied)} new files to R2."]
    lines += [f"- {key}" for key in result.copied]
    if result.missing_from_tigris:
        lines.append(f"{len(result.missing_from_tigris)} files are in R2 but no longer in Tigris:")
        lines += [f"- {key}" for key in result.missing_from_tigris]
    report = "\n".join(lines)
    print(report)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report + "\n")


if __name__ == "__main__":
    main()
