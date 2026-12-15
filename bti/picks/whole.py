"""Compare the painted surfaces of reproductions without relying on titles or colours."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

from bti.media import contentbox

# A photograph trimmed by 1.5% on each edge still shows about 94% of the work.
COVERAGE = 0.90
SIDE = 640
MAX_BORDER = 0.06
UNVERIFIED = "whole_unverified"
PARTIAL = "main_painting_partial"
DIFFERENT = "main_painting_mismatch"
MESSAGES = {
    UNVERIFIED: "Chưa xác minh được ảnh chụp đủ toàn bộ tranh bằng ảnh tham chiếu.",
    PARTIAL: "Ảnh tranh chính chỉ chụp một phần tác phẩm.",
    DIFFERENT: "Ảnh tranh chính không khớp với ảnh tham chiếu của tác phẩm.",
}


@dataclass(frozen=True)
class Comparison:
    status: str
    reference_coverage: float = 0
    candidate_coverage: float = 0

    @property
    def reason(self) -> str:
        if self.status in ("partial", "coverage"):
            return (f"the pictures do not cover the same painted area (candidate covers "
                    f"{self.reference_coverage:.0%} of reference, reference covers {self.candidate_coverage:.0%} of candidate)")
        return "the picture does not match the reference"


def features(path):
    import cv2

    box = contentbox.find(path)
    with Image.open(path) as image:
        image.draft("L", (SIDE, SIDE))
        image = ImageOps.exif_transpose(image).convert("L")
        # contentbox uses coordinates of the full, oriented image. Read its
        # dimensions separately because JPEG draft decoding can reduce them.
        if box and box["how"] == "found":
            with Image.open(path) as full:
                w, h = full.size
                if full.getexif().get(274) in (5, 6, 7, 8):
                    w, h = h, w
            left, top, right, bottom = box["x0"] / w, box["y0"] / h, box["x1"] / w, box["y1"] / h
            if max(left, top, 1 - right, 1 - bottom) <= MAX_BORDER:
                image = image.crop((round(left * image.width), round(top * image.height),
                                    round(right * image.width), round(bottom * image.height)))
        image.thumbnail((SIDE, SIDE), Image.Resampling.LANCZOS)
        pixels = np.asarray(image)
    points, descriptors = cv2.SIFT_create(nfeatures=2200).detectAndCompute(pixels, None)
    return image.size, points, descriptors


def compare_features(candidate, reference) -> Comparison:
    import cv2

    (cw, ch), cp, cd = candidate
    (rw, rh), rp, rd = reference
    if cd is None or rd is None or len(cd) < 2 or len(rd) < 2:
        return Comparison("different")
    matcher = cv2.BFMatcher()
    reverse = {pair[0].queryIdx: pair[0].trainIdx for pair in matcher.knnMatch(rd, cd, k=2)
               if pair[0].distance < .78 * pair[1].distance}
    matches = [a for a, b in matcher.knnMatch(cd, rd, k=2)
               if a.distance < .78 * b.distance and reverse.get(a.trainIdx) == a.queryIdx]
    if len(matches) < 12:
        return Comparison("different")
    src = np.float32([cp[m.queryIdx].pt for m in matches])
    dst = np.float32([rp[m.trainIdx].pt for m in matches])
    matrix, mask = cv2.estimateAffine2D(src, dst, ransacReprojThreshold=3)
    if matrix is None or np.linalg.det(matrix[:, :2]) <= 0 or np.count_nonzero(mask) < max(12, len(matches) * .35):
        return Comparison("different")
    candidate_box = np.float32([[0, 0], [cw, 0], [cw, ch], [0, ch]])
    projected = cv2.transform(candidate_box[None], matrix)[0]
    reference_box = np.float32([[0, 0], [rw, 0], [rw, rh], [0, rh]])
    overlap, _ = cv2.intersectConvexConvex(projected, reference_box)
    rc = min(1., overlap / (rw * rh))
    cc = min(1., overlap / cv2.contourArea(projected))
    if min(rc, cc) >= COVERAGE:
        # Require matches spread across the image, rather than a single motif
        # that happens to occur in two paintings.
        matched = dst[mask.ravel().astype(bool)]
        if cv2.contourArea(cv2.convexHull(matched)) >= .15 * rw * rh:
            return Comparison("whole", rc, cc)
        return Comparison("different")
    return Comparison("partial" if rc < COVERAGE <= cc else "coverage", rc, cc)


def compare_whole(candidate, reference) -> Comparison:
    """Compare two image paths. Measure overlap against COVERAGE in both directions."""
    return compare_features(features(candidate), features(reference))
