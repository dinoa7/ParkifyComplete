#!/usr/bin/env python3
"""Score the exported detector on a test split, in terms a parking app cares about.

    python vision/evaluate.py --data data/pklot/same-lot --split test

mAP is the standard detection metric, but "how many spaces did it get right?"
is the number that matters here. For every labelled space the script finds the
best overlapping prediction (IoU >= 0.5) and reports:

  spot recall        share of labelled spaces the model found at all
  status accuracy    of the found spaces, share with the right empty/occupied label
  end-to-end         share of ALL labelled spaces found AND labelled correctly
  free-count error   per image: |predicted free spaces - true free spaces|

It runs the ONNX model through vision/detector.py, the same path the API uses.
"""
import argparse
import glob
import json
import os
import sys
import time

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vision.detector import DEFAULT_WEIGHTS, SpotDetector, iou_one_to_many  # noqa: E402


def read_labels(path, width, height):
    """YOLO label file -> (classes, boxes as x1 y1 x2 y2 in pixels)."""
    classes, boxes = [], []
    with open(path) as f:
        for line in f:
            c, cx, cy, w, h = line.split()
            cx, cy, w, h = float(cx) * width, float(cy) * height, float(w) * width, float(h) * height
            classes.append(int(c))
            boxes.append([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2])
    return np.array(classes, dtype=int), np.array(boxes, dtype=float).reshape(-1, 4)


def match(gt_boxes, pred_boxes, pred_conf, iou_threshold=0.5):
    """One-to-one matching, most confident prediction first.

    Returns an array with, for each ground-truth box, the index of its prediction or -1.
    """
    assigned = np.full(len(gt_boxes), -1, dtype=int)
    if not len(gt_boxes) or not len(pred_boxes):
        return assigned
    for p in np.argsort(-pred_conf):
        ious = iou_one_to_many(pred_boxes[p], gt_boxes)
        ious[assigned >= 0] = 0  # a labelled space can be claimed once
        best = int(ious.argmax())
        if ious[best] >= iou_threshold:
            assigned[best] = p
    return assigned


def score_image(gt_cls, gt_boxes, detections):
    pred_boxes = np.array([d["box"] for d in detections], dtype=float).reshape(-1, 4)
    pred_conf = np.array([d["confidence"] for d in detections], dtype=float)
    pred_cls = np.array([0 if d["status"] == "empty" else 1 for d in detections], dtype=int)
    assigned = match(gt_boxes, pred_boxes, pred_conf)
    found = assigned >= 0
    correct = found & (pred_cls[assigned.clip(0)] == gt_cls) if len(pred_cls) else np.zeros(len(gt_cls), bool)
    confusion = np.zeros((2, 2), dtype=int)  # rows: truth, columns: prediction
    for t, p in zip(gt_cls[found], pred_cls[assigned[found]]):
        confusion[t, p] += 1
    return {"spots": len(gt_cls), "found": int(found.sum()), "correct": int(correct.sum()),
            "extra": int(len(detections) - found.sum()), "confusion": confusion,
            "free_true": int((gt_cls == 0).sum()), "free_pred": int((pred_cls == 0).sum())}


def evaluate(detector, data_dir, split, limit=None):
    images = sorted(glob.glob(os.path.join(data_dir, "images", split, "*.jpg")))
    if limit and limit < len(images):  # evenly spaced, so a subset still covers every lot and time of day
        step = len(images) / limit
        images = [images[int(i * step)] for i in range(limit)]
    totals = {"spots": 0, "found": 0, "correct": 0, "extra": 0}
    confusion = np.zeros((2, 2), dtype=int)
    free_errors, seconds = [], []
    for path in images:
        image = Image.open(path)
        label = os.path.join(data_dir, "labels", split, os.path.splitext(os.path.basename(path))[0] + ".txt")
        gt_cls, gt_boxes = read_labels(label, *image.size)
        start = time.perf_counter()
        detections = detector.detect(image)
        seconds.append(time.perf_counter() - start)
        s = score_image(gt_cls, gt_boxes, detections)
        for k in totals:
            totals[k] += s[k]
        confusion += s["confusion"]
        free_errors.append(abs(s["free_pred"] - s["free_true"]))
    found = max(totals["found"], 1)
    return {
        "images": len(images), "spots": totals["spots"],
        "spot_recall": round(totals["found"] / max(totals["spots"], 1), 4),
        "status_accuracy": round(totals["correct"] / found, 4),
        "end_to_end_accuracy": round(totals["correct"] / max(totals["spots"], 1), 4),
        "extra_detections_per_image": round(totals["extra"] / max(len(images), 1), 2),
        "free_count_mae": round(float(np.mean(free_errors)), 2) if free_errors else None,
        "free_count_median_error": float(np.median(free_errors)) if free_errors else None,
        "spots_per_image": round(totals["spots"] / max(len(images), 1), 1),
        "confusion": {"empty_as_empty": int(confusion[0, 0]), "empty_as_occupied": int(confusion[0, 1]),
                      "occupied_as_empty": int(confusion[1, 0]), "occupied_as_occupied": int(confusion[1, 1])},
        "ms_per_image_cpu": round(1000 * float(np.median(seconds)), 1) if seconds else None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", required=True, help="dataset folder made by prepare_data.py")
    p.add_argument("--split", default="test")
    p.add_argument("--weights", default=DEFAULT_WEIGHTS)
    p.add_argument("--conf", type=float, default=0.25)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--json", help="write the result here as well")
    args = p.parse_args()

    result = evaluate(SpotDetector(args.weights, conf=args.conf), args.data, args.split, args.limit)
    print(json.dumps(result, indent=2))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=2)


if __name__ == "__main__":
    main()
