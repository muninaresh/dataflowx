"""Where the shipped sample files live, and how tests stage them.

Sample mappings read their input from `source_files/` and write to `target_files/`, both relative to the data root (the
`samples/` folder in development, `/data` in Docker). A test that runs a sample mapping against a temporary data root
copies the input files into the same layout with stage_sources().
"""
import shutil
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
SOURCE_DIR = "source_files"
TARGET_DIR = "target_files"
SAMPLE_SOURCES = SAMPLES / SOURCE_DIR


def stage_sources(root, *names):
    """Copy sample input files (all of them when no name is given) into <root>/source_files/."""
    dest = Path(root) / SOURCE_DIR
    dest.mkdir(parents=True, exist_ok=True)
    for name in names or [p.name for p in SAMPLE_SOURCES.glob("*.csv")]:
        shutil.copy(SAMPLE_SOURCES / name, dest / name)
    return dest
