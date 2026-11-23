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

BASE = "https://github.com/shenpi1982/huazhu-drawing-review-windows-worker/releases/download/A-20261123/"
BLOCK_SIZE = 2 * 1024 * 1024
FILES = {
    "windows-prompt.txt": [
        2985,
        "6d0e251421621e27cf091de43878fcd33c0e78db7694739ae20cc866d701930d",
        [
            "6d0e251421621e27cf091de43878fcd33c0e78db7694739ae20cc866d701930d"
        ]
    ],
    "windows-review-A.zip": [
        55321092,
        "c068a0662d8de96ea5b4cfec15b2dc4ecf43880768be85c1f60f134f458e3f28",
        [
            "5b7f0113ef4a1e8bd61f9a50cce0f80aba9c4e76873c8199ea25985e7c3a6279",
            "e2475c98138b10f4cfd42edcd682e960ba0ea723a777f063a6901e9d3c0fe90b",
            "f5e749855a7d4ef7c8b23b23e3af87c0cdebbe791b30684e57ec7d6577a0f666",
            "cff1b37c5e6048de15e968590fae40609b0a9bc3a44ebd076388fb8889136e03",
            "1561cd990cae7deceac624a6f7db5c3db854edf6a899b225ae3b67766debdfa4",
            "d408af312b2e2e2795d8474865e570c725fad4eaa5b5403665c95010f2dfe4a4",
            "220ad082aec1a01dc43f348296d9b7949d17ebcb5aa957e08c9ce27526a64108",
            "39ae27a25559630cdbd302189c69a5a25fe675baad9461e68d9162102d609e91",
            "0a47afa8b041ef126f9af0cf66538e47ff980a1bcfb3a97c4cf5fae4ea633ee6",
            "7e90bd1ccdae4819465615a928b9c36a6d715de886bb2e2591bf5f9d31514184",
            "da1e7d51b932fa55ceba4f8081475522a612225a022de3a6f2ecd1e6d99e51e3",
            "0398bc055e496e496c7257f5b597bff84e276d887f527454b1cd9e43ec48958e",
            "a67b782da4c973f38bde70c4a80fec3950fa651da49d780f7ea91997e4267328",
            "35bbcb3dce5b1937f812db6699ca881726b3ab927358f69d65b8abd3a35c5b53",
            "d867050bcbb22b248186185f8450fc1705f6afe39c30f3b680d874d15121b7c6",
            "a67fd7d22e0d2af3a72a4fe81148981dcb8a471914dca7a98d5cc3be5ebc8dee",
            "79951576b9dd4bd1c3e9198a317881e63ab74f015b267884fb02406a7b91600c",
            "0e0f9343b5ccfecd518e6a2b6249cd6feeb34d1d3277a07918af0a03d624f39d",
            "4500a9cf2e68346912e30d8e1f320806476d356562c1a0518a46bd4ec19d42b8",
            "9cf032dc716b6264667f32475a5e6d33f6943eef98832c2022ad930914f05924",
            "a8cd3ce048eeb20e7796a52e47ab372177c24cdc1c61b56614e19ca959430ca1",
            "cf565fdc2ee8183dcec25bb33210b6b2cec1dd9234b9faa87a9e2a0c2f260e06",
            "d48c7055f89b837e2df6d9bbfdfc271036cf1b88ff8d02fb2a2254ceb4f419d6",
            "3729d09d824de9bb5b7f2d9f980fd0f3d2b74d828735d1513f05cd3808e6dc49",
            "29c55482f14f60b4022ef2cca3020e0393283061b0c1e5698953359e489b40da",
            "15779995019efa847cb055e7791e65765fae9295f5f637939d5d2d66cda45b3f",
            "a3e5b97d5799fe991e14172bb4b2e39266c4d4b69ee5ec3dd2aca84444b2b73b"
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

