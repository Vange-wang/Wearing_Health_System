"""Install the pinned Mandarin voice from an official release or local archive."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen


NAME = "vits-piper-zh_CN-xiao_ya-medium"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{NAME}.tar.bz2"
DIGEST = "9396a3dffbb95b037acaa18094500f58d0db9a7c4f2689554e2539717cf0db65"
FILES = ("date.fst", "number.fst", "phone.fst", "tokens.txt", "lexicon.txt",
         "zh_CN-xiao_ya-medium.onnx", "zh_CN-xiao_ya-medium.onnx.json", "MODEL_CARD")


def install(archive, dest):
    if hashlib.file_digest(archive, "sha256").hexdigest() != DIGEST:
        raise ValueError("Voice archive checksum mismatch")
    archive.seek(0)
    with tarfile.open(fileobj=archive, mode="r:bz2") as bundle:
        for filename in FILES:
            entry = bundle.getmember(f"{NAME}/{filename}")
            if not entry.isfile():
                raise ValueError("Unexpected voice file type")
            with bundle.extractfile(entry) as source, (dest / filename).open("xb") as out:
                shutil.copyfileobj(source, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Local .tar.bz2, instead of downloading")
    args = parser.parse_args()
    models = Path(__file__).resolve().parents[1] / "models"
    models.mkdir(exist_ok=True)
    target = models / NAME
    if target.exists():
        raise SystemExit(f"Preserved existing model at {target}")
    with tempfile.TemporaryDirectory(dir=models) as temp:
        staging = Path(temp) / NAME
        staging.mkdir()
        archive = args.archive or Path(temp) / "voice.tar.bz2"
        if not args.archive:
            with urlopen(URL, timeout=90) as src, archive.open("xb") as out:
                shutil.copyfileobj(src, out)
        with archive.open("rb") as source:
            install(source, staging)
        staging.rename(target)
    print(target)
