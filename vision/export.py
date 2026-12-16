#!/usr/bin/env python3
"""Export a trained checkpoint to ONNX for vision/detector.py.

    python vision/export.py runs/parkify/same-lot/weights/best.pt
"""
import argparse
import os
import shutil

from ultralytics import YOLO

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("checkpoint")
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--out", default=os.path.join(HERE, "weights", "parkify-spots.onnx"))
    args = p.parse_args()

    # NMS is left out of the graph: detector.py does it in numpy, which keeps the
    # ONNX file runnable on any ONNX Runtime build and lets us use class-agnostic NMS.
    path = YOLO(args.checkpoint).export(format="onnx", imgsz=args.imgsz, opset=12, simplify=True,
                                        dynamic=False, nms=False)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    shutil.copyfile(path, args.out)
    print(f"wrote {args.out} ({os.path.getsize(args.out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
