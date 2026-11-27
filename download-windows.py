"""Download and verify the public Windows worker handoff. Re-run to resume."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import http.client
import os
from pathlib import Path
import shutil
import time
import urllib.error
import urllib.request

BASE = "https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/download/A-20261127/"
BLOCK_SIZE = 2 * 1024 * 1024
FILES = {
    "windows-prompt.txt": [
        3296,
        "c6eaf93470ba3e5a62b0d2dc860fc1a56624c319b480ba0410c55f87374801c4",
        [
            "c6eaf93470ba3e5a62b0d2dc860fc1a56624c319b480ba0410c55f87374801c4"
        ]
    ],
    "windows-review-A-20261127.zip": [
        54874220,
        "0dbc40d360b2b4578de0675b0e5d98ba320e2f98258e0ce46ad7f4a13bcc661b",
        [
            "7b7308933466530c1605af3122a4e16d72d3df9f4bd021dbba962b168701f2b9",
            "33c7350ad0ee236e8afcb26bd5e78803a856bcd2564674e9c1ba61972372f6a3",
            "0807a24e7b9057dd85f7b83280a6b20f8017583e7ce9bb1f49bd0d1232df6a0d",
            "fafb4925b859d906ca10fbed5fa5b305da0590c263ea20c3a0dda1120058893a",
            "7b1a82523d28695ba9e67af97ea3c8ad93466aaeff38a0930679de8f4556d1b8",
            "209081c1eefc2814f0c384500a38a9ef1e66e08b86d24c661738e8bfca93fc4e",
            "f258acca17077337e4f852a4b9f2fe7573fe4518bd4871332e226e9683488e6b",
            "7392e26fd4f9607600b44b3a687312b5fcbc76af75f9f06db6a786006753ec4b",
            "1f10ebe17e961f127005966a39fd7e9d7e61d918bce7c3a6c592ac11f603141a",
            "64f0f2c1e3f6ec59037c766478b24e58cfcaa76da8cc4de6e0a290552acdaef0",
            "8c65e6c1c6697b24748f79839b2e13bcde9635c0cd1acdad04db22beb5b246aa",
            "16ade4cb91f4cdfb6dd060d2b106731e21fd6440c545e4dac62cf29ce17184ae",
            "cd062306ab0de4b0fa3b8d393f6b787d6b1c90ab2d7def17b5d43d5c757fc361",
            "32c9b77a16af03b73c2f5df635897aad32252aa0bd41757253bb911f83249ee1",
            "4203f9274de6c6bce6e39a0379abc54abc323197f0693e597aed6cc7e48d2e00",
            "005df765aaf557ee012c06393147491ae27f16b3b16462be303de29b566de8c8",
            "f47234465801e407133c20937efbd056ea3913d4e1730d9d26be1497fdf83aab",
            "9af29c08f244caf8489ab7f3e50e0f770e0ebe7f5d3232488cf43dd2de08e825",
            "7f2cf9c829e944fb0a8ad2c9c9cdf16b4c9870eb999381fa0dbf6ee5e8b7fbb7",
            "697147356525d1f776f4053fa8f3eaba345fbc38ae8ac30cb79c1a3a79f04a8f",
            "1d13b18310ce17443a255134897cccf70fe608e5364e48f2b9948591447c9c1a",
            "af66e30e68fb1c2f417c94675ef79429bcd0b390af573a8770fe4d99538b0cc6",
            "9f48244571002404b477800a2021dc665d22775de128789edb27ef65b6230791",
            "da451dde8280b7292d1eccaa8b9c2d08fc14af25443d45d54ce578ce39d44772",
            "f128db66e939a8aa8e3e24ae570797da413730a2d766791a8963fe4896916baa",
            "fd323d6da0b5ad7cee7049af3b889cd7dfea9113f13dd5ee05cb378ceeb31fd3",
            "11efe03767240c0e939d230a381751e01b4950db291c3111dcf388f648d1f7c2"
        ]
    ]
}

def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(data)
    return digest.hexdigest()


def download_part(name, size, cache, index, digest):
    start = index * BLOCK_SIZE
    stop = min(size, start + BLOCK_SIZE)
    length = stop - start
    path = cache / f"{index:04d}.part"
    for attempt in range(18):
        offset = path.stat().st_size if path.exists() else 0
        if offset == length and checksum(path) == digest:
            return path
        if offset >= length:
            path.unlink()
            offset = 0
        first = start + offset
        request = urllib.request.Request(
            BASE + name + f"?part={index}&start={first}&v={time.time_ns()}",
            headers={"Range": f"bytes={first}-{stop-1}", "Accept-Encoding": "identity",
                     "User-Agent": "Huazhu-Windows-Download"},
        )
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                if response.status == 206:
                    if response.headers.get("Content-Range") != f"bytes {first}-{stop-1}/{size}":
                        raise OSError("Unexpected byte range")
                elif response.status != 200 or first != 0 or stop != size:
                    raise OSError("Expected a partial response")
                with path.open("ab") as dest:
                    remaining = length - offset
                    while remaining:
                        data = response.read(min(65536, remaining))
                        if not data:
                            break
                        dest.write(data)
                        remaining -= len(data)
            if path.stat().st_size == length and checksum(path) == digest:
                return path
        except (OSError, http.client.HTTPException) as error:
            if attempt == 17:
                raise RuntimeError(f"Could not download {name}, block {index + 1}. Re-run to resume.") from error
        time.sleep(min(attempt + 1, 5))
    raise RuntimeError(f"Invalid or incomplete block in {name}. Re-run to resume.")


def receive(name, info, directory, workers):
    size, digest, parts = info
    target = directory / name
    if target.is_file() and target.stat().st_size == size and checksum(target) == digest:
        print(f"Verified existing {target}", flush=True)
        return
    cache = directory / (".partial-" + digest[:20])
    cache.mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        tasks = [executor.submit(download_part, name, size, cache, i, expected)
                 for i, expected in enumerate(parts)]
        for count, task in enumerate(as_completed(tasks), 1):
            task.result()
            if count % 8 == 0 or count == len(parts):
                print(f"{name}: {count}/{len(parts)} blocks verified", flush=True)
    candidate = cache / "assembled"
    paths = [cache / f"{i:04d}.part" for i in range(len(parts))]
    with candidate.open("wb") as assembled:
        for path in paths:
            with path.open("rb") as source:
                shutil.copyfileobj(source, assembled)
    if candidate.stat().st_size != size or checksum(candidate) != digest:
        raise RuntimeError("Final checksum mismatch: " + name)
    os.replace(candidate, target)
    for path in paths:
        path.unlink()
    cache.rmdir()
    print(f"Verified {name} ({size:,} bytes)", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path("huazhu-windows-download"))
    parser.add_argument("--workers", type=int, default=8, choices=range(1, 17), metavar="1..16")
    args = parser.parse_args()
    args.dir.mkdir(parents=True, exist_ok=True)
    for name, info in FILES.items():
        receive(name, info, args.dir, args.workers)
    print("Ready:", args.dir.resolve())


if __name__ == "__main__":
    main()

