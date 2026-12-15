# Licence notice for `vision/`

The rest of this repository is MIT licensed. This folder is different in two ways.

**Ultralytics YOLO (AGPL-3.0).** `train.py` and `export.py` use the Ultralytics library, and
`weights/parkify-spots.onnx` is a model trained with it from Ultralytics' pretrained YOLO11n
weights. Ultralytics distributes its code and models under the GNU AGPL-3.0. Treat the training
scripts and the weights file in this folder as AGPL-3.0 as well: if you run a modified version
as a network service you must offer its source. A commercial product would need an Ultralytics
Enterprise licence or a different detector. https://github.com/ultralytics/ultralytics

`detector.py` and `evaluate.py` do not import Ultralytics. They use only numpy, Pillow and
ONNX Runtime (MIT).

**PKLot images (CC BY 4.0).** The photos in `samples/` come from the PKLot dataset and are used
under the Creative Commons Attribution 4.0 licence. The dataset itself is not included.

> P. Almeida, L. S. Oliveira, A. S. Britto Jr., E. J. Silva Jr., A. Koerich,
> "PKLot: A robust dataset for parking lot classification",
> Expert Systems with Applications, 42(11), 2015.

Space annotations are from MetaPKLot, which revised and extended the PKLot labels:
https://github.com/DSBD-Research/MetaPKLot-Dataset
