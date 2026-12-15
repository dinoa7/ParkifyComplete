#!/usr/bin/env python3
"""Fine-tune a YOLO detector on a dataset made by prepare_data.py.

    python vision/train.py --data data/pklot/same-lot/data.yaml --name same-lot

Defaults are sized for a CPU-only machine (nano model, 640 px, few epochs).
On a GPU, raise --epochs and --imgsz and remove the image caps in prepare_data.py.
Uses Ultralytics YOLO, which is AGPL-3.0 licensed (see vision/README.md).
"""
import argparse

import torch
from ultralytics import YOLO


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", required=True)
    p.add_argument("--name", required=True, help="run name under --project")
    p.add_argument("--model", default="yolo11n.pt", help="pretrained checkpoint to start from")
    p.add_argument("--epochs", type=int, default=12)
    p.add_argument("--imgsz", type=int, default=640)
    p.add_argument("--batch", type=int, default=8)
    p.add_argument("--project", default="runs/parkify")
    p.add_argument("--device", default=None, help="e.g. 0 for the first GPU; default picks automatically")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()

    if not torch.cuda.is_available():
        torch.set_num_threads(max(1, torch.get_num_threads()))
    model = YOLO(args.model)
    model.train(
        data=args.data, epochs=args.epochs, imgsz=args.imgsz, batch=args.batch,
        project=args.project, name=args.name, exist_ok=True, device=args.device,
        workers=args.workers, seed=args.seed, deterministic=True,
        # A fixed camera looks at a fixed car park, so heavy geometric augmentation
        # is not needed. Mosaic is kept for small-object robustness, and horizontal
        # flip is on because spaces look the same mirrored.
        mosaic=1.0, close_mosaic=2, fliplr=0.5, degrees=0.0, scale=0.3, translate=0.1,
        hsv_h=0.015, hsv_s=0.5, hsv_v=0.4,   # colour jitter stands in for weather and time of day
        max_det=600,                          # PUCPR frames hold about 200 spaces
        patience=0, plots=False, verbose=False,
    )


if __name__ == "__main__":
    main()
