"""Generate a fictional SPECIMEN identity card for demos and smoke tests.

The card belongs to the fictional "Republic of Demoland" and is watermarked
SPECIMEN, so it can never be mistaken for a real document. Use your own photo
as the portrait to demo a successful verification with your own selfie.

Usage (from the backend directory)::

    python scripts/make_specimen_card.py --photo me.jpg --out specimen.jpg
    python scripts/make_specimen_card.py --photo me.jpg --scene --out specimen_photo.jpg   # perspective "phone photo"
    python scripts/make_specimen_card.py --expired --out expired.jpg                       # for the rejection demo
    python scripts/make_specimen_card.py --mrz --out with_mrz.jpg                          # adds a valid TD1 MRZ
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.extraction.mrz import check_digit

W, H = 1000, 630
FONT = cv2.FONT_HERSHEY_DUPLEX


def put(img, text, org, scale=0.8, color=(30, 30, 30), thickness=2):
    cv2.putText(img, text, org, FONT, scale, color, thickness, cv2.LINE_AA)


def portrait(photo: Path | None) -> np.ndarray:
    size = (230, 290)
    if photo is None:
        tile = np.full((size[1], size[0], 3), (200, 205, 210), np.uint8)
        cv2.circle(tile, (115, 110), 60, (150, 150, 160), -1)
        cv2.ellipse(tile, (115, 290), (100, 90), 0, 180, 360, (150, 150, 160), -1)
        return tile
    image = cv2.imread(str(photo))
    if image is None:
        raise SystemExit(f"Cannot read photo {photo}")
    model = Path(__file__).resolve().parents[1] / "models" / "face_detection_yunet_2023mar.onnx"
    h, w = image.shape[:2]
    x0, y0, x1, y1 = 0, 0, w, h
    if model.exists():
        detector = cv2.FaceDetectorYN.create(str(model), "", (w, h), 0.6)
        _, faces = detector.detect(image)
        if faces is not None and len(faces):
            fx, fy, fw, fh = faces[0][:4]
            cx, cy = fx + fw / 2, fy + fh / 2
            half_w, half_h = fw * 0.95, fh * 1.2
            x0, y0 = int(max(0, cx - half_w)), int(max(0, cy - half_h))
            x1, y1 = int(min(w, cx + half_w)), int(min(h, cy + half_h))
    return cv2.resize(image[y0:y1, x0:x1], size, interpolation=cv2.INTER_AREA)


def mrz_td1(doc_no: str, dob: date, sex: str, expiry: date, surname: str, given: str) -> list[str]:
    doc = (doc_no.replace("-", "")[:9]).ljust(9, "<")
    l1 = f"IDDML{doc}{check_digit(doc)}".ljust(30, "<")
    b, e = dob.strftime("%y%m%d"), expiry.strftime("%y%m%d")
    l2 = f"{b}{check_digit(b)}{sex}{e}{check_digit(e)}DML".ljust(29, "<")
    composite = l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]
    l2 += str(check_digit(composite))
    l3 = f"{surname}<<{given.replace(' ', '<')}".ljust(30, "<")[:30]
    return [l1, l2, l3]


def make_card(args) -> np.ndarray:
    today = date.today()
    expiry = today - timedelta(days=400) if args.expired else today + timedelta(days=365 * 6)
    issue = expiry - timedelta(days=365 * 10)
    dob = date(1994, 8, 14)

    card = np.zeros((H, W, 3), np.uint8)
    for y in range(H):  # soft gradient background
        card[y, :] = (235 - y * 0.05, 228 - y * 0.03, 205 + y * 0.02)
    cv2.rectangle(card, (0, 0), (W, 95), (90, 120, 40), -1)
    put(card, "REPUBLIC OF DEMOLAND", (30, 45), 1.1, (255, 255, 255), 2)
    put(card, "NATIONAL IDENTITY CARD", (30, 82), 0.8, (235, 245, 220), 2)

    card[120:410, 40:270] = portrait(args.photo)
    cv2.rectangle(card, (40, 120), (270, 410), (60, 60, 60), 2)

    x = 310
    rows = [
        ("Name", args.name),
        ("Father Name", "JAMES SAMPLE"),
        ("Gender", args.sex),
        ("Identity Number", args.id_number),
        ("Date of Birth", dob.strftime("%d.%m.%Y")),
    ]
    y = 140
    for label, value in rows:
        put(card, label, (x, y), 0.6, (90, 90, 90), 1)
        put(card, value, (x, y + 32), 0.95, (20, 20, 20), 2)
        y += 60
    put(card, "Date of Issue", (40, 450), 0.6, (90, 90, 90), 1)
    put(card, "Date of Expiry", (310, 450), 0.6, (90, 90, 90), 1)
    put(card, issue.strftime("%d.%m.%Y"), (40, 485), 0.95, (20, 20, 20), 2)
    put(card, expiry.strftime("%d.%m.%Y"), (310, 485), 0.95, (20, 20, 20), 2)

    if args.mrz:
        given, _, surname = args.name.rpartition(" ")
        cv2.rectangle(card, (0, 515), (W, H), (245, 245, 245), -1)
        for i, line in enumerate(mrz_td1(args.id_number, dob, args.sex, expiry, surname, given)):
            cv2.putText(card, line, (30, 552 + i * 30), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2, cv2.LINE_AA)

    overlay = card.copy()  # diagonal SPECIMEN watermark (top-right, away from the data)
    put(overlay, "SPECIMEN", (640, 130), 1.6, (60, 60, 200), 4)
    return cv2.addWeighted(overlay, 0.35, card, 0.65, 0)


def as_phone_photo(card: np.ndarray) -> np.ndarray:
    rng = np.random.default_rng(42)
    scene = rng.integers(35, 75, size=(1200, 1600, 3)).astype(np.uint8)
    scene = cv2.GaussianBlur(scene, (5, 5), 0)
    src = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
    dst = np.float32([[290, 260], [1290, 220], [1340, 900], [250, 930]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(card, matrix, (1600, 1200))
    mask = cv2.warpPerspective(np.full((H, W), 255, np.uint8), matrix, (1600, 1200))
    scene[mask > 0] = warped[mask > 0]
    return scene


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--photo", type=Path, help="portrait photo to place on the card")
    parser.add_argument("--name", default="ALEX SAMPLE")
    parser.add_argument("--sex", default="M", choices=["M", "F", "X"])
    parser.add_argument("--id-number", default="12345-6789012-3")
    parser.add_argument("--expired", action="store_true", help="make an expired card")
    parser.add_argument("--mrz", action="store_true", help="add a TD1 machine readable zone")
    parser.add_argument("--scene", action="store_true", help="render as a perspective phone photo")
    parser.add_argument("--out", type=Path, default=Path("specimen_card.jpg"))
    args = parser.parse_args()
    card = make_card(args)
    image = as_phone_photo(card) if args.scene else card
    cv2.imwrite(str(args.out), image, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    print(f"Wrote {args.out} ({image.shape[1]}x{image.shape[0]})")


if __name__ == "__main__":
    main()
