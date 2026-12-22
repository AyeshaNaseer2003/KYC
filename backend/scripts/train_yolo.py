"""Fine-tune a YOLO model to localise ID cards.

Requires the optional ML stack: ``pip install -r requirements-ml.txt``.

Dataset (YOLO format)::

    datasets/id_cards/
      images/train/*.jpg   images/val/*.jpg
      labels/train/*.txt   labels/val/*.txt     # one line per card: "0 cx cy w h" (normalised)

Good public starting points: MIDV-500 / MIDV-2020 (identity documents in the
wild) or an "ID card detection" dataset exported from Roboflow Universe in
"YOLOv8" format - check each dataset's licence. Add your own photos of
specimen cards for the document types you support.

Usage (from the backend directory)::

    python scripts/train_yolo.py --data datasets/id_cards/data.yaml --epochs 60
    python scripts/train_yolo.py --data datasets/id_cards/data.yaml --obb   # oriented boxes

The best weights are copied to ``models/id_card_yolo.pt``, which the API picks
up automatically (CARD_DETECTOR=auto).
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", required=True, help="path to the dataset YAML (names: {0: id_card})")
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--obb", action="store_true", help="train an oriented-bounding-box model")
    parser.add_argument("--device", default=None, help="e.g. 0 for the first GPU, cpu for CPU")
    args = parser.parse_args()

    from ultralytics import YOLO

    base = "yolo11n-obb.pt" if args.obb else "yolo11n.pt"
    model = YOLO(base)
    results = model.train(
        data=args.data,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        project="runs/id_card",
        degrees=15,  # cards are photographed at an angle
        perspective=0.0005,
        fliplr=0.0,  # text is not mirror-symmetric
    )
    best = Path(results.save_dir) / "weights" / "best.pt"
    MODELS_DIR.mkdir(exist_ok=True)
    shutil.copy(best, MODELS_DIR / "id_card_yolo.pt")
    print(f"Copied {best} -> {MODELS_DIR / 'id_card_yolo.pt'}")
    metrics = model.val(data=args.data)
    print(f"mAP50-95: {metrics.box.map:.3f}  mAP50: {metrics.box.map50:.3f}")


if __name__ == "__main__":
    main()
