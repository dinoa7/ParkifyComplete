"""Parking space detector: runs the exported YOLO model with ONNX Runtime.

Needs only numpy, Pillow and onnxruntime, so the API can serve it without
PyTorch. The same code is used by the evaluation script, so the accuracy
numbers in the README are for exactly what the API runs.

    from vision.detector import SpotDetector
    result = SpotDetector().analyze(Image.open("lot.jpg"))
    result["free"], result["occupied"], result["spots"]
"""
import os

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_WEIGHTS = os.path.join(HERE, "weights", "parkify-spots.onnx")
CLASSES = ("empty", "occupied")
PAD_VALUE = 114  # grey border used by YOLO letterboxing


def letterbox(image: Image.Image, size: int):
    """Resize keeping aspect ratio and pad to size x size.

    Returns the CHW float32 array in 0..1 plus (scale, pad_x, pad_y) to map
    boxes back to the original image.
    """
    w, h = image.size
    scale = min(size / w, size / h)
    new_w, new_h = round(w * scale), round(h * scale)
    resized = image.convert("RGB").resize((new_w, new_h), Image.BILINEAR)
    canvas = np.full((size, size, 3), PAD_VALUE, dtype=np.uint8)
    pad_x, pad_y = (size - new_w) // 2, (size - new_h) // 2
    canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = np.asarray(resized)
    return canvas.transpose(2, 0, 1).astype(np.float32) / 255.0, (scale, pad_x, pad_y)


def iou_one_to_many(box, boxes):
    """IoU between one box and an array of boxes, all as x1, y1, x2, y2."""
    x1 = np.maximum(box[0], boxes[:, 0])
    y1 = np.maximum(box[1], boxes[:, 1])
    x2 = np.minimum(box[2], boxes[:, 2])
    y2 = np.minimum(box[3], boxes[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area = (box[2] - box[0]) * (box[3] - box[1])
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    return inter / np.maximum(area + areas - inter, 1e-9)


def nms(boxes, scores, iou_threshold):
    """Greedy non-maximum suppression. Returns the indices to keep, best first.

    Class-agnostic on purpose: one parking space is either empty or occupied, so
    an "empty" box and an "occupied" box on the same space are duplicates.
    """
    order = np.argsort(-scores)
    keep = []
    while order.size:
        best = order[0]
        keep.append(int(best))
        if order.size == 1:
            break
        rest = order[1:]
        order = rest[iou_one_to_many(boxes[best], boxes[rest]) <= iou_threshold]
    return keep


def decode(output, meta, image_size, conf_threshold, iou_threshold, max_det=600):
    """Turn the raw model output into boxes in original-image pixels.

    output: array of shape (4 + classes, N) with rows cx, cy, w, h, then one
    score per class, in letterboxed input pixels (the YOLO export format).
    """
    scale, pad_x, pad_y = meta
    preds = output.T  # (N, 4 + classes)
    scores = preds[:, 4:]
    cls = scores.argmax(axis=1)
    conf = scores.max(axis=1)
    mask = conf >= conf_threshold
    preds, cls, conf = preds[mask], cls[mask], conf[mask]
    if not len(preds):
        return []

    cx, cy, w, h = preds[:, 0], preds[:, 1], preds[:, 2], preds[:, 3]
    boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad_x) / scale
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad_y) / scale
    img_w, img_h = image_size
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, img_w)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, img_h)

    keep = nms(boxes, conf, iou_threshold)[:max_det]
    return [{"status": CLASSES[int(cls[i])], "confidence": round(float(conf[i]), 3),
             "box": [round(float(v), 1) for v in boxes[i]]} for i in keep]


class SpotDetector:
    def __init__(self, weights: str = DEFAULT_WEIGHTS, conf: float = 0.25, iou: float = 0.5):
        import onnxruntime as ort  # imported here so the API starts without it

        if not os.path.exists(weights):
            raise FileNotFoundError(f"model weights not found: {weights}")
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self.session = ort.InferenceSession(weights, options, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])
        self.conf, self.iou = conf, iou

    def detect(self, image: Image.Image):
        """List of {"status", "confidence", "box": [x1, y1, x2, y2]} for one image."""
        tensor, meta = letterbox(image, self.size)
        output = self.session.run(None, {self.input_name: tensor[None]})[0][0]
        return decode(output, meta, image.size, self.conf, self.iou)

    def analyze(self, image: Image.Image):
        """Detections plus the numbers a driver cares about."""
        spots = self.detect(image)
        free = sum(s["status"] == "empty" for s in spots)
        return {"width": image.size[0], "height": image.size[1], "spots_found": len(spots),
                "free": free, "occupied": len(spots) - free, "spots": spots}
