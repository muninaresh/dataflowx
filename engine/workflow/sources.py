"""Collections a For Each loop can iterate over. Files are confined to the data root (same rule as the ETL engine)."""
import csv
import glob
from pathlib import Path

from ..ops import resolve_path

MAX_ITEMS = 10_000


class SourceError(Exception):
    pass


def list_files(data_root, pattern):
    root = Path(data_root).resolve()
    if pattern.startswith(("/", "\\")) or ".." in pattern:
        raise SourceError("the file pattern must stay inside the data folder")
    out = []
    for p in sorted(glob.glob(str(root / pattern), recursive=False)):
        real = Path(p).resolve()
        if real.is_file() and real.is_relative_to(root):
            out.append(real.relative_to(root).as_posix())
        if len(out) > MAX_ITEMS:
            raise SourceError(f"more than {MAX_ITEMS} files match")
    return out


def read_records(data_root, path, delimiter=","):
    try:
        full = resolve_path(data_root, path)
        with open(full, newline="", encoding="utf-8-sig") as fh:
            out = []
            for row in csv.DictReader(fh, delimiter=delimiter or ","):
                out.append({k: v for k, v in row.items() if k is not None})
                if len(out) > MAX_ITEMS:
                    raise SourceError(f"the file has more than {MAX_ITEMS} records")
            return out
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise SourceError(f"cannot read records from {path!r}: {type(exc).__name__}")
    except SourceError:
        raise
    except Exception as exc:          # resolve_path refuses paths outside the data root
        raise SourceError(str(exc))
