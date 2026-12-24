#!/usr/bin/env python3
"""Download catalogued book-cover sources and create lightweight WebP assets."""
import io
import json
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "sources" / "covers.json"
MAX_EDGE = 640
MAX_BYTES = 100 * 1024
BASE_QUALITY = 78


def download_image(url: str, referer: str | None = None) -> bytes:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; MinhaEstanteCatalog/1.0)",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=35) as response:
        content_type = response.headers.get("Content-Type", "")
        payload = response.read(12 * 1024 * 1024 + 1)
    if len(payload) > 12 * 1024 * 1024:
        raise ValueError("imagem de origem excede 12 MB")
    if not content_type.lower().startswith("image/"):
        raise ValueError(f"origem não retornou imagem (Content-Type: {content_type})")
    return payload


def optimize(payload: bytes, crop: list[float] | None = None, quad: list[float] | None = None, quad_size: list[int] | None = None) -> tuple[bytes, tuple[int, int]]:
    with Image.open(io.BytesIO(payload)) as opened:
        image = ImageOps.exif_transpose(opened)
        image.load()

    if image.width < 100 or image.height < 100:
        raise ValueError(f"resolução original insuficiente: {image.width}x{image.height}")

    # Optional normalized perspective correction: points are UL, LL, LR, UR.
    if quad:
        if len(quad) != 8 or any(point < 0 or point > 1 for point in quad):
            raise ValueError("coordenadas de perspectiva inválidas")
        if not quad_size or len(quad_size) != 2 or min(quad_size) < 100:
            raise ValueError("tamanho de saída da perspectiva inválido")
        data = tuple(
            round(value * (image.width if index % 2 == 0 else image.height))
            for index, value in enumerate(quad)
        )
        image = image.transform(
            tuple(quad_size),
            Image.Transform.QUAD,
            data,
            resample=Image.Resampling.BICUBIC,
        )
    # Optional normalized crop [left, top, right, bottom], relative to source size.
    elif crop:
        if len(crop) != 4 or not (0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
            raise ValueError("coordenadas de recorte inválidas")
        left, top, right, bottom = crop
        box = (
            round(image.width * left),
            round(image.height * top),
            round(image.width * right),
            round(image.height * bottom),
        )
        image = image.crop(box)

    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    # Flatten transparency on white so transparent product-photo backgrounds
    # do not render as black in the shelf UI.
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel("A"))
        image = background
    elif image.mode != "RGB":
        image = image.convert("RGB")

    for quality in (BASE_QUALITY, 74, 70, 66):
        buffer = io.BytesIO()
        image.save(
            buffer,
            format="WEBP",
            quality=quality,
            method=6,
            optimize=True,
        )
        result = buffer.getvalue()
        if len(result) <= MAX_BYTES:
            return result, image.size

    # If a source is unusually complex, reduce its dimensions before sacrificing
    # more visible detail. Never upscale a small source.
    while max(image.size) > 440:
        new_size = (max(1, int(image.width * 0.9)), max(1, int(image.height * 0.9)))
        image = image.resize(new_size, Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", quality=68, method=6, optimize=True)
        result = buffer.getvalue()
        if len(result) <= MAX_BYTES:
            return result, image.size

    return result, image.size


def main() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    successes, failures = 0, []

    for item in manifest["covers"]:
        book_id = int(item["id_excel"])
        target = ROOT / "livros" / f"{book_id:03d}" / "capa.webp"

        if item.get("source_type") == "user_upload":
            print(f"SKIP {book_id:03d}: imagem fornecida pelo usuário já está no repositório")
            continue

        if target.exists() and not item.get("force", False):
            print(f"SKIP {book_id:03d}: já existe {target.relative_to(ROOT)}")
            continue

        try:
            payload = download_image(item["image_url"], item.get("page_url"))
            optimized, dimensions = optimize(payload, item.get("crop"), item.get("quad"), item.get("quad_size"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(optimized)
            print(
                f"OK {book_id:03d}: {dimensions[0]}x{dimensions[1]}, "
                f"{len(optimized):,} bytes -> {target.relative_to(ROOT)}"
            )
            successes += 1
        except Exception as exc:
            failures.append((book_id, str(exc)))
            print(f"FALHA {book_id:03d}: {exc}", file=sys.stderr)

    print(f"\nResumo: {successes} capas processadas; {len(failures)} falhas.")
    for book_id, message in failures:
        print(f"- {book_id:03d}: {message}")
    # Partial batches are useful: successfully downloaded files are committed,
    # while any failures remain visible in the workflow log.
    return 0 if successes or not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
