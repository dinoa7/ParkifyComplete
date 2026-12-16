"""Camera occupancy: pre/post-processing, scoring logic, and the API endpoints.

The maths tests need numpy and Pillow. Tests that run the real model also need
onnxruntime and the weights file, and are skipped without them.
"""
import io
import json
import os
import sys

import pytest

from conftest import ROOT

np = pytest.importorskip('numpy')
PIL_Image = pytest.importorskip('PIL.Image')

sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'api'))

from vision import detector  # noqa: E402
from vision import evaluate  # noqa: E402

try:
    import onnxruntime  # noqa: F401
    HAVE_MODEL = os.path.exists(detector.DEFAULT_WEIGHTS)
except ImportError:
    HAVE_MODEL = False
needs_model = pytest.mark.skipif(not HAVE_MODEL, reason='needs onnxruntime and vision/weights')
SAMPLES = os.path.join(ROOT, 'vision', 'samples')


# ---- letterbox ----

def test_letterbox_keeps_aspect_ratio_and_pads():
    img = PIL_Image.new('RGB', (1280, 720), (255, 0, 0))
    tensor, (scale, pad_x, pad_y) = detector.letterbox(img, 640)
    assert tensor.shape == (3, 640, 640) and tensor.dtype == np.float32
    assert scale == 0.5 and pad_x == 0 and pad_y == 140
    assert tensor[:, 0, 0].tolist() == pytest.approx([114 / 255] * 3)   # grey padding
    assert tensor[:, 320, 320].tolist() == pytest.approx([1.0, 0.0, 0.0])  # image content


def test_letterbox_handles_portrait_and_grayscale():
    tensor, (scale, pad_x, pad_y) = detector.letterbox(PIL_Image.new('L', (300, 600), 200), 640)
    assert tensor.shape == (3, 640, 640)
    assert pad_y == 0 and pad_x == 160 and scale == pytest.approx(640 / 600)


# ---- IoU and NMS ----

def test_iou():
    boxes = np.array([[0, 0, 10, 10], [5, 0, 15, 10], [20, 20, 30, 30]], dtype=float)
    ious = detector.iou_one_to_many(boxes[0], boxes)
    assert ious.tolist() == pytest.approx([1.0, 1 / 3, 0.0])


def test_nms_keeps_best_of_overlapping_boxes():
    boxes = np.array([[0, 0, 10, 10], [1, 0, 11, 10], [50, 50, 60, 60]], dtype=float)
    scores = np.array([0.6, 0.9, 0.5])
    assert detector.nms(boxes, scores, 0.5) == [1, 2]


def test_nms_is_class_agnostic_by_design():
    """An 'empty' and an 'occupied' box on the same space must collapse to one."""
    out = model_output([(100, 100, 40, 40, 0.9, 0.0), (101, 100, 40, 40, 0.0, 0.6)])
    spots = detector.decode(out, (1.0, 0, 0), (640, 640), 0.25, 0.5)
    assert len(spots) == 1 and spots[0]['status'] == 'empty'


def test_nms_empty_input():
    assert detector.nms(np.zeros((0, 4)), np.zeros(0), 0.5) == []


# ---- decode ----

def model_output(rows):
    """Build a fake model output of shape (6, N) from (cx, cy, w, h, p_empty, p_occupied) rows."""
    return np.array(rows, dtype=np.float32).T


def test_decode_maps_boxes_back_to_the_original_image():
    # 1280x720 image letterboxed to 640: scale 0.5, 140 px padding top and bottom
    out = model_output([(320, 320, 40, 20, 0.1, 0.8)])
    spots = detector.decode(out, (0.5, 0, 140), (1280, 720), 0.25, 0.5)
    assert spots == [{'status': 'occupied', 'confidence': 0.8, 'box': [600.0, 340.0, 680.0, 380.0]}]


def test_decode_drops_low_confidence_and_clips_to_image():
    out = model_output([(5, 5, 40, 40, 0.9, 0.0), (300, 300, 20, 20, 0.2, 0.1)])
    spots = detector.decode(out, (1.0, 0, 0), (640, 640), 0.25, 0.5)
    assert len(spots) == 1
    assert spots[0]['box'] == [0.0, 0.0, 25.0, 25.0]


def test_decode_with_nothing_detected():
    assert detector.decode(model_output([(1, 1, 1, 1, 0.01, 0.01)]), (1.0, 0, 0), (640, 640), 0.25, 0.5) == []


def test_decode_respects_max_det():
    rows = [(20 + 30 * i, 20, 20, 20, 0.9, 0.0) for i in range(15)]
    assert len(detector.decode(model_output(rows), (1.0, 0, 0), (640, 640), 0.25, 0.5, max_det=10)) == 10


# ---- scoring used for the published accuracy numbers ----

def det(box, status, conf=0.9):
    return {'box': box, 'status': status, 'confidence': conf}


def test_score_image_counts_found_correct_and_extra():
    gt_cls = np.array([0, 1, 1])
    gt_boxes = np.array([[0, 0, 10, 10], [20, 0, 30, 10], [40, 0, 50, 10]], dtype=float)
    detections = [det([0, 0, 10, 10], 'empty'),       # right
                  det([20, 0, 30, 10], 'empty'),      # found, wrong status
                  det([80, 80, 90, 90], 'occupied')]  # not a labelled space
    s = evaluate.score_image(gt_cls, gt_boxes, detections)
    assert (s['spots'], s['found'], s['correct'], s['extra']) == (3, 2, 1, 1)
    assert s['confusion'].tolist() == [[1, 0], [1, 0]]
    assert (s['free_true'], s['free_pred']) == (1, 2)


def test_matching_is_one_to_one():
    """Two predictions on one space cannot both count as found."""
    gt_boxes = np.array([[0, 0, 10, 10]], dtype=float)
    s = evaluate.score_image(np.array([1]), gt_boxes,
                             [det([0, 0, 10, 10], 'occupied', 0.9), det([1, 0, 10, 10], 'occupied', 0.8)])
    assert s['found'] == 1 and s['extra'] == 1


def test_score_image_with_no_detections():
    s = evaluate.score_image(np.array([0, 1]), np.array([[0, 0, 5, 5], [9, 9, 20, 20]], dtype=float), [])
    assert s['found'] == 0 and s['correct'] == 0 and s['free_pred'] == 0


def test_read_labels_converts_yolo_format(tmp_path):
    f = tmp_path / 'a.txt'
    f.write_text('1 0.5 0.5 0.25 0.5\n0 0.1 0.1 0.2 0.2\n')
    cls, boxes = evaluate.read_labels(str(f), 400, 200)
    assert cls.tolist() == [1, 0]
    assert np.allclose(boxes, [[150, 50, 250, 150], [0, 0, 80, 40]])


# ---- data preparation ----

def test_day_split_is_chronological_and_disjoint():
    sys.path.insert(0, os.path.join(ROOT, 'vision'))
    import prepare_data
    images = [{'date': f'2013-01-{d:02d}', 'path': f'x{d}_{i}', 'boxes': [(0, 0, 0, 1, 1)]}
              for d in range(1, 11) for i in range(3)]
    splits, days = prepare_data.split_days(images)
    assert len(days['train']) == 6 and len(days['val']) == 2 and len(days['test']) == 2
    assert max(days['train']) < min(days['val']) and max(days['val']) < min(days['test'])
    assert not (days['train'] & days['test']) and not (days['train'] & days['val'])
    assert sum(len(v) for v in splits.values()) == 30


def test_published_splits_do_not_share_days():
    path = os.path.join(ROOT, 'vision', 'results', 'splits.json')
    if not os.path.exists(path):
        pytest.skip('no published split file')
    for lot, days in json.load(open(path))['days'].items():
        assert not set(days['train']) & set(days['test']), lot
        assert not set(days['train']) & set(days['val']), lot
        assert not set(days['val']) & set(days['test']), lot


# ---- real model ----

@needs_model
def test_model_finds_spaces_in_a_sample_photo():
    samples = json.load(open(os.path.join(SAMPLES, 'samples.json')))['samples']
    d = detector.SpotDetector()
    for sample in samples:
        result = d.analyze(PIL_Image.open(os.path.join(SAMPLES, sample['file'])))
        assert result['free'] + result['occupied'] == result['spots_found']
        # each sample records the labelled count; the model should be close to it
        assert abs(result['spots_found'] - sample['labelled_spaces']) <= 0.15 * sample['labelled_spaces'], sample['name']
        assert abs(result['free'] - sample['labelled_free']) <= max(3, 0.15 * sample['labelled_spaces']), sample['name']


@pytest.fixture
def api(db, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv('PARKIFY_INGEST', 'none')
    monkeypatch.delenv('PARKIFY_MQTT_HOST', raising=False)
    import app as api_module
    with TestClient(api_module.app) as client:
        yield client


@needs_model
def test_api_lists_and_analyses_samples(api):
    samples = api.get('/api/camera/samples').json()['samples']
    assert samples
    name = samples[0]['name']
    assert api.get(f'/api/camera/samples/{name}').headers['content-type'] == 'image/jpeg'
    result = api.get(f'/api/camera/samples/{name}/analysis').json()
    assert result['spots_found'] > 0 and result['sample']['name'] == name
    assert set(result['spots'][0]) == {'status', 'confidence', 'box'}


@needs_model
def test_api_analyses_an_uploaded_image(api):
    sample = json.load(open(os.path.join(SAMPLES, 'samples.json')))['samples'][0]
    data = open(os.path.join(SAMPLES, sample['file']), 'rb').read()
    result = api.post('/api/camera/analyze', content=data, headers={'Content-Type': 'image/jpeg'}).json()
    assert result['spots_found'] > 0 and result['width'] == 1280


@needs_model
def test_api_finds_nothing_in_a_blank_image(api):
    buf = io.BytesIO()
    PIL_Image.new('RGB', (640, 480), (90, 90, 90)).save(buf, 'JPEG')
    result = api.post('/api/camera/analyze', content=buf.getvalue()).json()
    assert result['spots_found'] == 0 and result['free'] == 0


def test_api_rejects_bad_uploads(api):
    assert api.post('/api/camera/analyze', content=b'').status_code == 400
    assert api.post('/api/camera/analyze', content=b'definitely not an image').status_code in (400, 503)
    assert api.post('/api/camera/analyze', content=b'x' * (8 * 1024 * 1024 + 1)).status_code == 413


def test_api_sample_names_cannot_escape_the_samples_folder(api):
    for name in ['..%2F..%2FREADME.md', 'samples.json', 'nope']:
        assert api.get(f'/api/camera/samples/{name}').status_code == 404
        assert api.get(f'/api/camera/samples/{name}/analysis').status_code == 404


def test_camera_page_and_other_endpoints_still_work(api):
    assert api.get('/camera').status_code == 200
    assert api.get('/api/parking-status').status_code == 200
    assert api.get('/').status_code == 200
