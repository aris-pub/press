#!/usr/bin/env python3
"""Copy every paper file that is new in Tigris to the backup bucket at Cloudflare R2.

Runs every night from .github/workflows/paper-backup.yml. Papers never change after
upload, so the backup only adds files. It never deletes or replaces a file in R2. A file
that is gone from Tigris stays in R2, and the run fails, because Press never deletes a
paper file. The workflow emails Leo about every failed run.

The repository is public, so anyone can read the log of a run, and Tigris also holds the
files of uploads that were never published. The output therefore holds counts and no file
names. To see the names, run the script on your own machine with --names.
"""

import argparse
import asyncio
from dataclasses import dataclass, field
import hashlib
import mimetypes
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from botocore.exceptions import ClientError  # noqa: E402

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
    """A copy in R2 differs from the file in Tigris. Holds the file's key."""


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
            raise BackupError(key)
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


def _count(files: list[str]) -> str:
    return "1 file" if len(files) == 1 else f"{len(files)} files"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Copy new paper files from Tigris to R2.")
    parser.add_argument("--names", action="store_true", help="print the names of the files")
    names = parser.parse_args(argv).names

    tigris, r2 = storages_from_environment()
    try:
        result = asyncio.run(back_up(tigris, r2))
    except BackupError as error:
        sys.exit("A copy in R2 differs from the file in Tigris" + (f": {error}" if names else "."))
    except Exception as error:
        # The message of a storage error can hold the address of the file.
        if names:
            raise
        reason = type(error).__name__
        if isinstance(error, ClientError):
            reason += f" {error.response['Error']['Code']}"
        sys.exit(f"The backup stopped: {reason}. Run this script with --names to see the details.")

    report = [f"Copied {len(result.copied)} new files to R2."]
    if result.missing_from_tigris:
        report.append(f"{_count(result.missing_from_tigris)} in R2 but no longer in Tigris.")
    print("\n".join(report))
    if names:
        for key in result.copied:
            print(f"copied: {key}")
        for key in result.missing_from_tigris:
            print(f"no longer in Tigris: {key}")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write("\n\n".join(report) + "\n")

    if result.missing_from_tigris:
        sys.exit("Files are missing from Tigris. Run this script with --names to see which.")


if __name__ == "__main__":
    main()
