# Camera occupancy: counting free spaces with YOLO

Parkify's prototype counts cars at the gate with ultrasonic sensors. That tells you how many
cars are inside, but not which spaces are free, and it drifts if a car is missed. This folder
adds a second, independent way to measure occupancy: a small YOLO detector that looks at a
photo of the car park and marks every space as **empty** or **occupied**.

<p align="center"><img src="../docs/images/camera-demo.jpg" alt="Camera demo page with detected spaces" width="90%"></p>

It was added in December 2026 with AI assistance. It runs on photos from a public dataset. It
has **not** been connected to a camera on the Parkify prototype, and it does not feed the
garage counts in the database.

## Try it

```bash
docker compose up --build      # then open http://localhost:8000/camera
```

or without Docker:

```bash
pip install -r api/requirements.txt -r vision/requirements.txt
uvicorn app:app --app-dir api   # http://localhost:8000/camera
```

| Endpoint | Returns |
| --- | --- |
| `GET /camera` | Demo page: pick a sample photo or upload one |
| `GET /api/camera/samples` | The bundled sample photos |
| `GET /api/camera/samples/{name}/analysis` | Spaces found in one sample |
| `POST /api/camera/analyze` | Spaces found in the image sent as the request body (JPEG or PNG, up to 8 MB) |

A result looks like `{"spots_found": 35, "free": 5, "occupied": 30, "spots": [{"status": "occupied", "confidence": 0.91, "box": [x1, y1, x2, y2]}, ...]}`.

## Data

[PKLot](https://web.inf.ufpr.br/vri/databases/parking-lot-database/) (Almeida et al., 2015) has
about 12,000 photos of three camera views of two university car parks in Brazil, taken every
five minutes over several weeks in sunny, cloudy and rainy weather. The space outlines and
labels used here come from [MetaPKLot](https://github.com/DSBD-Research/MetaPKLot-Dataset),
which hosts the images on GitHub with revised annotations.

The model was trained on a CPU, so it uses a subset: 2,185 downloaded photos, of which
`prepare_data.py` picked the ones below (evenly spaced through each day).

Splits are **by day**, never by photo. Consecutive photos from the same camera are nearly
identical, so a random split would put near-copies of the test photos in the training set
and inflate the score. Each camera's days are sorted by date; the earliest 60% are for
training, the next 20% for validation and the latest 20% for testing. The exact days are in
[`results/splits.json`](results/splits.json).

| Experiment | Train | Validation | Test |
| --- | --- | --- | --- |
| **Same car parks, later days** | 660 photos, 17 days, all 3 views | 240 photos, 6 days | 240 photos, 6 days (13,262 empty and 8,818 occupied spaces) |
| **Unseen car park** | 440 photos from UFPR04 and UFPR05 | 160 photos | 80 photos of PUCPR, a view the model never saw |

## Results

Measured by `evaluate.py` on the exported ONNX model, the same code path the API uses, at a
confidence threshold of 0.25. A labelled space counts as *found* when a detection overlaps it
with IoU of at least 0.5.

| Test set | Photos | Labelled spaces | Spaces found | Status correct (of found) | Found and correct | Free-count error per photo | Extra boxes per photo |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Same car parks, later days** | 240 | 22,080 | 99.2% | 98.6% | 97.9% | 1.76 | 5.1 |
| PUCPR only (195 spaces per photo) | 80 | 15,600 | 99.1% | 98.1% | 97.3% | 5.0 | 11.18 |
| UFPR04 only (35 spaces per photo) | 80 | 2,800 | 98.8% | 99.8% | 98.6% | 0.21 | 3.15 |
| UFPR05 only (46 spaces per photo) | 80 | 3,680 | 100.0% | 100.0% | 100.0% | 0.06 | 0.97 |
| **Unseen car park** (trained without PUCPR) | 80 | 15,600 | 2.9% | 100.0% | 2.9% | 119.09 | 8.95 |

Detection mAP from Ultralytics on the same test sets: mAP50 0.984 and mAP50-95
0.688 for the same-car-park model, mAP50 0.081 and mAP50-95
0.016 for the unseen-car-park model.

Of the spaces found in the same-car-park test, 285 empty spaces were called occupied and
14 occupied spaces were called empty, out of 22,080.
Inference took a median of 167 ms per photo on 4 CPU cores while another job was running.

### How to read these numbers

- **The same-car-park result is the realistic one for a fixed camera.** A camera bolted to a
  building sees the same spaces every day, and you would train on photos from that camera.
  On days it never saw, the model gets about 97.9% of spaces right.
- **The unseen-car-park result is the honest limit.** A model trained only on the two
  UFPR views found just 2.9% of the spaces in PUCPR, so its free count was off by about
  119 spaces per photo. That is a failure, and it is reported as one. PUCPR is shot from
  much higher up, with 195 small spaces per photo instead of 35 to 46 large ones, and two
  camera views are not enough for the model to learn what a parking space looks like in
  general. The few spaces it did find had the right status, which is why that column reads
  100%. In practice this means **the model has to be trained on photos from the camera it
  will be used with**.
- **"Extra boxes"** are detections that match no labelled space. PKLot does not label every
  space in view (the far rows of PUCPR are unlabelled), so some of these are real spaces and
  cars that the dataset ignores, and some are mistakes. They add to the free-count error.
- The model has also learned *where* the labelled spaces are in these three views. On a
  photo from a different camera it will find fewer spaces. The upload box on the demo page
  lets you see that for yourself.
- This is a nano model (YOLO11n, 2.6 M parameters) trained for 16 epochs at 640 px on a CPU
  with 660 photos. PUCPR spaces are about 25 px wide at that size. A GPU run on the full
  dataset at higher resolution should do better; `retrain_on_gpu.ipynb` is set up for that
  but has not been run yet, so it comes with no numbers.

## Reproduce

```bash
pip install -r vision/requirements-train.txt
git clone --depth 1 https://github.com/DSBD-Research/MetaPKLot-Dataset.git   # about 5 GB
python vision/prepare_data.py --dataset MetaPKLot-Dataset --out data/pklot \
    --max-train-per-lot 220 --max-eval-per-lot 80
python vision/train.py --data data/pklot/same-lot/data.yaml  --name same-lot  --epochs 16
python vision/train.py --data data/pklot/cross-lot/data.yaml --name cross-lot --epochs 16
python vision/export.py runs/parkify/same-lot/weights/best.pt
python -m vision.evaluate --data data/pklot/same-lot --split test
```

The published numbers came from a partial download (every day folder was not fetched), so a
full clone picks slightly different days and photos and the numbers will differ a little.
The two training runs took about 50 and 30 minutes on 4 CPU cores.

## Files

```
detector.py            Inference with ONNX Runtime, numpy and Pillow (no Ultralytics, no PyTorch)
evaluate.py            Space-level scoring used for the table above
prepare_data.py        PKLot + MetaPKLot annotations -> YOLO datasets, split by day
train.py, export.py    Thin wrappers around Ultralytics for training and ONNX export
retrain_on_gpu.ipynb   Colab notebook for a full-size GPU run (not yet run)
weights/               The exported same-car-park model (10.7 MB)
samples/               Six PKLot test-day photos used by the demo page and tests
results/               Raw evaluation output and the list of days in each split
```

## Licence

This folder is not MIT like the rest of the repository. The training code uses Ultralytics
YOLO and the weights derive from it, so both fall under **AGPL-3.0**. The sample photos are
from PKLot under **CC BY 4.0**. Details and citations are in [LICENSE-NOTICE.md](LICENSE-NOTICE.md).
