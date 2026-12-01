"""Reproduce this exact three-line deletion without changing the checkout/index."""
from pathlib import Path
import hashlib
import json
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def reconstruct():
    manifest = json.loads((HERE / "source-manifest.json").read_text(encoding="utf-8"))
    # Git may materialize this text patch with CRLF on Windows. Hash its
    # canonical LF representation only; do not normalize either C source.
    patch = (HERE / "hint.patch").read_bytes().replace(b"\r\n", b"\n")
    digest = lambda value: hashlib.sha256(value).hexdigest()
    assert manifest["patch_sha256_basis"] == "canonical_lf_crlf_to_lf_only", "unsupported patch hash contract"
    assert b"\r" not in patch, "bare CR is not an accepted patch line ending"
    assert digest(patch) == manifest["patch_sha256"], "patch hash mismatch"
    reference = manifest["baseline_commit"] + ":" + manifest["source_path"]
    original = subprocess.check_output(["git", "show", reference], cwd=ROOT)
    assert digest(original) == manifest["baseline_sha256"], "baseline byte/hash mismatch"
    removed = [line[1:] for line in patch.splitlines() if line.startswith(b"-") and not line.startswith(b"---")]
    added = [line for line in patch.splitlines() if line.startswith(b"+") and not line.startswith(b"+++")]
    assert len(removed) == 3 and not added, "expected the fixed three-line deletion only"
    block = b"\r\n".join(removed) + b"\r\n"
    assert original.count(block) == 1, "deletion context is not unique"
    candidate = original.replace(block, b"", 1)
    assert digest(candidate) == manifest["candidate_sha256"], "candidate byte/hash mismatch"
    return original, candidate


if __name__ == "__main__":
    original, candidate = reconstruct()
    print(json.dumps({"status": "PASS", "baseline_sha256": hashlib.sha256(original).hexdigest(),
                      "candidate_sha256": hashlib.sha256(candidate).hexdigest(),
                      "deleted_lines": 3, "checkout_changed": False}))
