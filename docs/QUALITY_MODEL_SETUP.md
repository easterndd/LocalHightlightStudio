# Optional quality-model setup

The default desktop build remains usable when the optional quality models are
not installed.  Enable these only when a machine has sufficient CPU and disk
capacity for better subtitle/end-card signals and neural shot-boundary
detection.

## PaddleOCR: burned-in subtitles and end-card cards

Install the optional runtime in the backend virtual environment:

```powershell
pip install -r backend/requirements-quality.txt
```

Download the official PaddlePaddle models into the following local paths:

```text
C:\quality-models\PaddleOCR\PP-OCRv5_mobile_det
C:\quality-models\PaddleOCR\PP-OCRv5_mobile_rec
```

Each folder must contain `inference.yml`, `inference.json`, and
`inference.pdiparams`.  Set `LHS_PADDLEOCR_HOME` to use another parent folder.
Set `enable_ocr` to `true` through the configuration API.  The pipeline only
reads the first sampled frame of each candidate scene; it helps reject cards
such as “点击全集” and “下集预告” without attempting OCR on every frame.

## TransNetV2: neural shot boundaries

Install `transnetv2-pytorch` from `backend/requirements-quality.txt`.  Its
PyTorch weights are installed with the package.  A local copy of the
compatible 30.5MB weight file may also be retained at:

```text
C:\quality-models\TransNetV2\inference-pytorch\transnetv2-pytorch-weights.pth
```

Set `enable_transnet` to `true` through the configuration API.  It runs on CPU
so that video rendering and CLIP do not contend for a small GPU.  If either
optional model cannot load, the pipeline logs the reason and continues with
the existing PySceneDetect/visual-analysis path rather than failing the job.
