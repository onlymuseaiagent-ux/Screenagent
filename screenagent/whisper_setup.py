"""Install the pinned CPU-only whisper.cpp bundle next to this source tree."""

import argparse
import hashlib
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "whisper-runtime"
MODEL = "ggml-tiny-q5_1.bin"
FILES = ("whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll")
VERSION = "v1.8.3"
RELEASE = "https://github.com/ggml-org/whisper.cpp/releases/download/" + VERSION
DATA = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1"
ARTIFACTS = (
    ("runtime.zip", RELEASE + "/whisper-bin-x64.zip", 3_968_674,
     "d824b1e37599f882b396e73f1ee0bfd5d0529f700314c48311dcbd00b803321d"),
    (MODEL, DATA + "/" + MODEL, 32_152_673,
     "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"),
)
LICENSES = {
    "LICENSE-whisper.cpp.txt": "https://raw.githubusercontent.com/ggml-org/whisper.cpp/" + VERSION + "/LICENSE",
    "LICENSE-OpenAI-Whisper.txt": "https://raw.githubusercontent.com/openai/whisper/main/LICENSE",
}


def ready(root: Path = ROOT) -> bool:
    return all((root / name).is_file() for name in (*FILES, MODEL))


def fetch(name, url, length, digest, cache):
    if cache is None:
        with urlopen(url, timeout=60) as response:
            data = response.read(length + 1)
    else:
        data = (cache / name).read_bytes()
    if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Size or SHA-256 check failed: {name}")
    return data


def install(root=ROOT, cache=None):
    if ready(root):
        return
    if root.exists():
        raise ValueError(f"Move the incomplete folder before retrying: {root}")
    print("Preparing pinned Windows runtime and multilingual model (36 MB).", flush=True)
    runtime, model = (fetch(*item, cache) for item in ARTIFACTS)
    licenses = {}
    for name, url in LICENSES.items():
        if cache is None:
            with urlopen(url, timeout=30) as response:
                licenses[name] = response.read(8192)
        else:
            licenses[name] = (cache / name).read_bytes()
    # Stage next to the destination so a failed install never exposes partial files.
    with TemporaryDirectory(prefix=".whisper-", dir=root.parent) as path:
        candidate = Path(path) / "whisper-runtime"
        candidate.mkdir()
        with zipfile.ZipFile(io.BytesIO(runtime)) as archive:
            for file in FILES:
                (candidate / file).write_bytes(archive.read("Release/" + file))
        (candidate / MODEL).write_bytes(model)
        for name, content in licenses.items():
            (candidate / name).write_bytes(content)
        candidate.rename(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check files without downloading")
    parser.add_argument("--cache", type=Path, help="Install from a folder with the pinned archives")
    args = parser.parse_args()
    try:
        if not args.check:
            install(cache=args.cache)
        if ready():
            print("Whisper Tiny is ready. Run Start-Screenagent.cmd.")
            return 0
        print("Whisper Tiny files are missing.", file=sys.stderr)
    except (OSError, ValueError, zipfile.BadZipFile, KeyError) as error:
        print(f"Whisper setup failed: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
