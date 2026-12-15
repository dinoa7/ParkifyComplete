#!/usr/bin/env python3
"""Turn PKLot (MetaPKLot annotations) into YOLO-format datasets with honest splits.

    python vision/prepare_data.py --dataset ~/MetaPKLot-Dataset --out data/pklot

Two evaluation protocols are produced, because how you split decides what the
accuracy number means:

  same-lot    Train on early days, validate on later days, test on the latest
              days of the same three car parks. Frames are 5 minutes apart, so a
              random split would put near-identical images in train and test.
              Splitting by day, forward in time, answers "how well does it work
              next week on a camera it was trained on?"

  cross-lot   Train on two car parks and test on a third it has never seen
              (default: PUCPR). This answers "does it work on a new camera with
              no labelling?", which is a much harder question.

Each parking space is one box with class 0 (empty) or 1 (occupied).
Images are symlinked, not copied. Nothing here is committed to the repository.
"""
import argparse
import collections
import json
import os
import random
import tarfile

LOTS = {"PUCPR": "pucpr", "UFPR04": "ufpr04", "UFPR05": "ufpr05"}
CLASSES = ["empty", "occupied"]


def load_lot(dataset, lot):
    """Return {image path: (width, height, date, [(class, x, y, w, h), ...])} for images on disk."""
    stem = LOTS[lot]
    ann_dir = os.path.join(dataset, "annotations", "original", "spots", "PKLot")
    json_path = os.path.join(ann_dir, f"{stem}_spots.json")
    if not os.path.exists(json_path):
        with tarfile.open(os.path.join(ann_dir, f"{stem}_spots.tar.xz")) as tar:
            tar.extractall(ann_dir, filter="data")
    with open(json_path) as f:
        coco = json.load(f)

    images = {}
    for img in coco["images"]:
        path = os.path.join(dataset, img["file_name"])
        if os.path.exists(path):  # works with a partial download
            images[img["id"]] = {"path": path, "w": img["width"], "h": img["height"],
                                 "date": "-".join(f"{v:02d}" for v in img["date"]), "boxes": []}
    for ann in coco["annotations"]:
        img = images.get(ann["image_id"])
        if img is not None and ann["category_id"] in (0, 1):
            img["boxes"].append((ann["category_id"], *ann["bbox"]))
    return [v for v in images.values() if v["boxes"]]


def split_days(images, train=0.6, val=0.2):
    """Chronological split by calendar day: earliest days train, latest days test."""
    days = sorted({i["date"] for i in images})
    n_train = max(1, round(len(days) * train))
    n_val = max(1, round(len(days) * val))
    parts = {"train": set(days[:n_train]), "val": set(days[n_train:n_train + n_val]),
             "test": set(days[n_train + n_val:])}
    return {name: [i for i in images if i["date"] in ds] for name, ds in parts.items()}, parts


def cap(images, limit, rng):
    """Keep at most `limit` images, spread across days."""
    if limit is None or len(images) <= limit:
        return images
    by_day = collections.defaultdict(list)
    for i in sorted(images, key=lambda i: i["path"]):
        by_day[i["date"]].append(i)
    for v in by_day.values():
        rng.shuffle(v)
    out = []
    while len(out) < limit:
        for day in sorted(by_day):
            if by_day[day] and len(out) < limit:
                out.append(by_day[day].pop())
    return out


def write_split(out_dir, name, images):
    img_dir = os.path.join(out_dir, "images", name)
    lbl_dir = os.path.join(out_dir, "labels", name)
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(lbl_dir, exist_ok=True)
    for img in images:
        # lot name in the file name keeps the three car parks from colliding
        lot = img["path"].split(os.sep + "PKLot" + os.sep)[1].split(os.sep)[0]
        base = f"{lot}_{os.path.splitext(os.path.basename(img['path']))[0]}"
        link = os.path.join(img_dir, base + ".jpg")
        if not os.path.lexists(link):
            os.symlink(os.path.abspath(img["path"]), link)
        with open(os.path.join(lbl_dir, base + ".txt"), "w") as f:
            for cls, x, y, w, h in img["boxes"]:
                # clip to the image, then YOLO format: class cx cy w h, all 0..1
                x0, y0 = max(0.0, x), max(0.0, y)
                x1, y1 = min(img["w"], x + w), min(img["h"], y + h)
                if x1 - x0 < 2 or y1 - y0 < 2:
                    continue
                f.write(f"{cls} {(x0 + x1) / 2 / img['w']:.6f} {(y0 + y1) / 2 / img['h']:.6f} "
                        f"{(x1 - x0) / img['w']:.6f} {(y1 - y0) / img['h']:.6f}\n")


def write_yaml(out_dir):
    with open(os.path.join(out_dir, "data.yaml"), "w") as f:
        f.write(f"path: {os.path.abspath(out_dir)}\ntrain: images/train\nval: images/val\n"
                f"test: images/test\nnames:\n  0: empty\n  1: occupied\n")


def summarise(splits):
    out = {}
    for name, images in splits.items():
        boxes = collections.Counter(b[0] for i in images for b in i["boxes"])
        out[name] = {"images": len(images), "days": len({i["date"] for i in images}),
                     "empty": boxes[0], "occupied": boxes[1],
                     "lots": sorted({i["path"].split(os.sep + "PKLot" + os.sep)[1].split(os.sep)[0] for i in images})}
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--dataset", required=True, help="path to a clone of DSBD-Research/MetaPKLot-Dataset")
    p.add_argument("--out", default="data/pklot")
    p.add_argument("--holdout", default="PUCPR", choices=list(LOTS), help="unseen lot for cross-lot")
    p.add_argument("--max-train-per-lot", type=int, default=None, help="cap, for CPU-only training")
    p.add_argument("--max-eval-per-lot", type=int, default=None)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    rng = random.Random(args.seed)

    per_lot, day_info = {}, {}
    for lot in LOTS:
        images = load_lot(args.dataset, lot)
        if not images:
            raise SystemExit(f"No images found for {lot} under {args.dataset}/PKLot")
        splits, days = split_days(images)
        splits["train"] = cap(splits["train"], args.max_train_per_lot, rng)
        splits["val"] = cap(splits["val"], args.max_eval_per_lot, rng)
        splits["test"] = cap(splits["test"], args.max_eval_per_lot, rng)
        per_lot[lot] = splits
        day_info[lot] = {k: sorted(v) for k, v in days.items()}

    # same-lot: every lot contributes to every split, split by day
    same = {name: [i for lot in LOTS for i in per_lot[lot][name]] for name in ("train", "val", "test")}
    # cross-lot: the held-out lot appears only in test (its own test days, so the
    # two protocols are scored on the same held-out images for that lot)
    seen = [lot for lot in LOTS if lot != args.holdout]
    cross = {"train": [i for lot in seen for i in per_lot[lot]["train"]],
             "val": [i for lot in seen for i in per_lot[lot]["val"]],
             "test": list(per_lot[args.holdout]["test"])}

    summary = {"holdout": args.holdout, "days": day_info}
    for name, splits in (("same-lot", same), ("cross-lot", cross)):
        out_dir = os.path.join(args.out, name)
        for split, images in splits.items():
            write_split(out_dir, split, images)
        write_yaml(out_dir)
        summary[name] = summarise(splits)
    # per-lot test sets, to report same-lot accuracy for each camera separately
    for lot in LOTS:
        out_dir = os.path.join(args.out, f"test-{lot}")
        write_split(out_dir, "test", per_lot[lot]["test"])
        write_split(out_dir, "train", [])
        write_split(out_dir, "val", per_lot[lot]["test"])
        write_yaml(out_dir)

    with open(os.path.join(args.out, "splits.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "days"}, indent=2))


if __name__ == "__main__":
    main()
