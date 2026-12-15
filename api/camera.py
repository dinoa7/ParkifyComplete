"""Camera occupancy endpoints: count free parking spaces in a photo of a car park.

The model is a YOLO detector fine-tuned on the PKLot dataset (see vision/README.md).
This part of the API is optional. Without onnxruntime, Pillow or the weights file
the endpoints answer 503 and the rest of the API is unaffected.
"""
import io
import json
import os
import sys
import threading

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SAMPLES_DIR = os.path.join(ROOT, "vision", "samples")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000  # refuses "decompression bomb" images before decoding them

router = APIRouter()
_detector = None
_lock = threading.Lock()


def get_detector():
    """Load the model once, on first use."""
    global _detector
    with _lock:
        if _detector is None:
            try:
                if ROOT not in sys.path:
                    sys.path.insert(0, ROOT)
                from vision.detector import SpotDetector
                _detector = SpotDetector()
            except (ImportError, FileNotFoundError) as e:
                raise HTTPException(503, f"Camera model unavailable: {e}. See vision/README.md.")
        return _detector


def _samples():
    index = os.path.join(SAMPLES_DIR, "samples.json")
    if not os.path.exists(index):
        return {}
    with open(index) as f:
        return {s["name"]: s for s in json.load(f)["samples"]}


def _analyze(data: bytes):
    from PIL import Image, UnidentifiedImageError
    try:
        image = Image.open(io.BytesIO(data))
        if image.size[0] * image.size[1] > MAX_PIXELS:
            raise HTTPException(413, "Image has too many pixels.")
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        raise HTTPException(400, "Body is not an image this service can read (JPEG or PNG).")
    return get_detector().analyze(image)


@router.get("/api/camera/samples", tags=["camera"])
def list_samples():
    """Sample car park photos from PKLot test days (not used in training)."""
    return {"samples": list(_samples().values())}


@router.get("/api/camera/samples/{name}", tags=["camera"])
def sample_image(name: str):
    sample = _samples().get(name)  # only names from the index are served
    if sample is None:
        raise HTTPException(404, "No such sample")
    return FileResponse(os.path.join(SAMPLES_DIR, sample["file"]), media_type="image/jpeg")


@router.get("/api/camera/samples/{name}/analysis", tags=["camera"])
def sample_analysis(name: str):
    """Free and occupied spaces the model finds in one sample photo."""
    sample = _samples().get(name)
    if sample is None:
        raise HTTPException(404, "No such sample")
    with open(os.path.join(SAMPLES_DIR, sample["file"]), "rb") as f:
        result = _analyze(f.read())
    result["sample"] = sample
    return result


@router.post("/api/camera/analyze", tags=["camera"])
async def analyze_upload(request: Request):
    """Send a JPEG or PNG as the raw request body. Returns the spaces found.

    Example: curl --data-binary @lot.jpg -H "Content-Type: image/jpeg" localhost:8000/api/camera/analyze
    """
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Image larger than 8 MB.")
    data = bytearray()
    async for chunk in request.stream():  # enforce the limit even without a Content-Length
        data.extend(chunk)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Image larger than 8 MB.")
    if not data:
        raise HTTPException(400, "Empty body. Send the image bytes as the request body.")
    return _analyze(bytes(data))


@router.get("/camera", include_in_schema=False)
def camera_page():
    return FileResponse(os.path.join(STATIC_DIR, "camera.html"))
