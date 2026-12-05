import argparse
import hashlib
import json
from functools import lru_cache

from .store import RUNTIME


MODELS = {
    "encoder": (
        "sentence-transformers/all-MiniLM-L6-v2",
        "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        ["*.json", "*.txt", "1_Pooling/config.json", "model.safetensors", "README.md"],
    ),
    "generator": (
        "HuggingFaceTB/SmolLM2-135M-Instruct",
        "12fd25f77366fa6b3b4b768ec3050bf629380bac",
        ["config.json", "generation_config.json", "tokenizer*.json", "special_tokens_map.json",
         "vocab.json", "merges.txt", "model.safetensors", "README.md"],
    ),
}


def model_dir(name):
    directory = RUNTIME / "models" / name
    return directory if name == "encoder" else directory / MODELS[name][1][:12]


def checksum_file(path):
    with path.open("rb") as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1 << 20), b""):
            checksum.update(block)
    return checksum.hexdigest()


@lru_cache(maxsize=2)
def verified_model(name):
    folder = model_dir(name)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest["revision"] != MODELS[name][1] or not manifest["sha256"].get("model.safetensors"):
        raise ValueError("Unexpected model revision or missing model weights")
    for file, expected in manifest["sha256"].items():
        path = (folder / file).resolve()
        if not path.is_relative_to(folder.resolve()) or checksum_file(path) != expected:
            raise ValueError("Downloaded model checksum mismatch")
    return folder


def download(names):
    from huggingface_hub import snapshot_download

    for name in names:
        repository, revision, files = MODELS[name]
        folder = model_dir(name)
        snapshot_download(repository, revision=revision, local_dir=folder, allow_patterns=files, max_workers=2)
        checks = {}
        for path in sorted(folder.rglob("*")):
            if path.is_file() and ".cache" not in path.parts and path.name != "manifest.json":
                checks[path.relative_to(folder).as_posix()] = checksum_file(path)
        (folder / "manifest.json").write_text(json.dumps({
            "repository": repository, "revision": revision, "sha256": checks,
        }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="*", choices=sorted(MODELS))
    args = parser.parse_args()
    download(args.models or MODELS)
