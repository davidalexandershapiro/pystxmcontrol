"""Follow one object among several by correlation with a template of it.

When the sample turns, objects at different places on the stage move relative to each
other in the projection, and come in and out of the field.  The centre of everything in
the image, or the correlation of one whole image with another, then follows no object in
particular.  Two correlations are used instead:

* a :class:`Scene`, an earlier image of the whole field and where in it the object was.
  Similar objects cannot be told apart by their own images, but the arrangement around
  them says which is which.  Objects shift by a µm or so between nearby angles, so this
  match is a blurred one: it picks the object, and does not centre it;
* a :class:`Template`, an earlier image of the one object with everything else masked
  off, which centres it.

:func:`locate` does both.

Images are optical density, NaN where nothing was measured (:func:`unvisited`).  Shifts are ``(dy, dx)`` in µm from the image centre,
positive toward larger row/column index, as in :mod:`imaging`.
"""

from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from scipy.signal import fftconvolve

from pystxmcontrol.utils.rotation import imaging

#: Both images are smoothed by this sigma (µm) before comparing, so that noise, a little
#: defocus and structure inside the object (which changes with angle) count for less.
MATCH_BLUR_UM = 0.2
#: Scenes are smoothed by this sigma (µm): objects move relative to each other with angle.
SCENE_BLUR_UM = 0.7
#: Pixel (µm) scenes are compared at.
SCENE_STEP_UM = 0.25
#: Scene positions are ranked by how much signal both images show there times how far the
#: score is above this, so one object fitting another by chance does not beat several
#: fitting roughly.
SCENE_SCORE_ZERO = 0.6
#: Margin (µm) around the object that has to be empty for a perfect score.
MARGIN_UM = 0.5
#: At least this fraction of the object's optical density must lie inside the image.
MIN_IN_VIEW = 0.5
#: The object is within this distance (µm) of where the scene puts it.
SCENE_ERROR_UM = 2.0
#: Without a scene, peaks scoring within this of the best are equally good; the one nearest to where the
#: object is expected is taken.
SCORE_MARGIN = 0.1
#: A piece of the mask is the object alone if its box is the template's within this
#: fraction; otherwise something else has merged with it.
SIZE_TOL = 0.2
#: Pieces smaller than this fraction of the largest are specks of noise.
MIN_AREA = 0.2


def unvisited(counts) -> np.ndarray:
    """The corners a spiral scan never reaches: pixels without counts outside its circle.

    Taken as empty they would contradict objects known to be there."""
    counts = np.asarray(counts)
    h, w = counts.shape
    y, x = np.indices(counts.shape)
    r = np.hypot((y - (h - 1) / 2.0) / (h / 2.0), (x - (w - 1) / 2.0) / (w / 2.0))
    empty = (counts == 0) & (r > 0.9)
    # Smoothing the image has mixed them into their neighbours.
    return ndimage.binary_dilation(empty, iterations=2) if empty.any() else empty


class NotFound(ValueError):
    """The object is not in the image."""


@dataclass
class Template:
    """One object: its background-free optical density, zero elsewhere, on an odd-sized
    grid whose middle pixel is the object's centre."""

    image: np.ndarray
    xstep: float
    ystep: float
    size: tuple                        # (y, x) size of the object's box, µm

    @property
    def peak(self) -> float:
        return float(self.image.max())

    def resampled(self, xstep: float, ystep: float) -> np.ndarray:
        """The image at another pixel size, still centred on its middle pixel."""
        if np.isclose(xstep, self.xstep) and np.isclose(ystep, self.ystep):
            return self.image
        h, w = self.image.shape
        ny = int(np.ceil((h // 2) * self.ystep / ystep))
        nx = int(np.ceil((w // 2) * self.xstep / xstep))
        rows = np.arange(-ny, ny + 1) * ystep / self.ystep + h // 2
        cols = np.arange(-nx, nx + 1) * xstep / self.xstep + w // 2
        return ndimage.map_coordinates(self.image, np.meshgrid(rows, cols, indexing="ij"),
                                       order=1, cval=0.0)


@dataclass
class Scene:
    """The whole field around the object: optical density, pixel sizes, and the object's
    position ``(dy, dx)`` in µm from the image centre."""

    od: np.ndarray
    xstep: float
    ystep: float
    dy: float
    dx: float


@dataclass
class Reference:
    """What the sample and its surroundings looked like at one angle."""

    template: Template | None
    scene: Scene


@dataclass
class Location:
    """Where the object is.  *scene_score* is None without a scene, *score* when there was
    no template to compare with; *template* is None when the object was not seen whole
    and by itself."""

    dy: float
    dx: float
    score: float | None
    template: Template | None
    scene_score: float | None = None


def locate(od, xstep: float, ystep: float, template: Template | None = None,
           scene: Scene | None = None, expected=(0.0, 0.0),
           threshold: float = 0.3, noise_sigma: float = 6.0, level: float | None = None,
           open_kernel: int = 3, close_kernel: int = 3, min_score: float = 0.0,
           min_scene_score: float = 0.0, within: float | None = None) -> Location:
    """Find the object in the image *od*.

    With a *template* the object is where the template matches best (*min_score* at least).
    If it stands there by itself, the centre of its bounding box is the answer: that is
    the same point of the object at every angle, so errors do not add up from one template
    to the next.  If it touches another object or the edge of the image, the correlation
    peak is the answer.

    A *scene* gives where the object is, within SCENE_ERROR_UM, replacing *expected*; a
    better match with the template further away is another object.  The scene has to match
    by *min_scene_score*.  In a small image with one object in it, that object fits any of
    the scene's: *within* says how far (µm, 1 sigma) the object can be from *expected*, for
    an image taken where it was just found, and settles which it is.

    Without a template, the object is the piece of the mask nearest to *expected* (µm from the
    image centre).

    *threshold* is the mask threshold as a fraction of the template's maximum (of the
    image's, without a template); *level* sets it instead, as density above the
    background.  Raises :class:`NotFound` if there is no match, or
    nothing in the image stands *noise_sigma* sigmas above its background.
    """
    od = np.asarray(od, float)
    seen = np.isfinite(od)
    peak = float(od[seen].max()) if seen.any() else 0.0
    background = od[seen & (np.nan_to_num(od) < threshold * peak)]
    if peak <= 0 or background.size < 10 or \
            peak < background.mean() + noise_sigma * background.std():
        raise NotFound("nothing in the image stands above the background noise")
    matched = None
    if scene is not None:
        expected, matched = scene_shift(od, xstep, ystep, scene, expected, within)
        half = np.array(od.shape) * (ystep, xstep) / 2.0
        if np.any(np.abs(expected) > half):
            raise NotFound("the sample is outside the image, going by its surroundings")
        if matched < min_scene_score:
            raise NotFound(f"what is in the image does not match the sample's surroundings "
                           f"(score {matched:.2f}, {min_scene_score:g} needed)")
    od = ndimage.gaussian_filter(np.where(seen, od - np.median(background), 0.0),
                                 (MATCH_BLUR_UM / ystep, MATCH_BLUR_UM / xstep))
    if level is None:
        level = threshold * (template.peak if template else float(od.max()))
    pieces, boxes = _pieces(od, level, open_kernel, close_kernel)
    middle = (np.array(od.shape) - 1) / 2.0
    step = np.array([ystep, xstep])

    if template is None:
        if not boxes:
            raise NotFound("sample mask is empty: nothing above the threshold")
        index = min(boxes, key=lambda i: np.hypot(*((_centre(boxes[i]) - middle) * step
                                                    - expected)))
        dy, dx = (_centre(boxes[index]) - middle) * step
        whole = _whole(pieces == index, boxes[index], seen)
        return Location(float(dy), float(dx), None,
                        _cut(od, pieces == index, boxes[index], xstep, ystep)
                        if whole else None, matched)

    score = match_score(od, template.resampled(xstep, ystep), xstep, ystep, seen)
    if scene is not None:
        rows, cols = np.indices(od.shape)
        far = np.hypot((rows - middle[0]) * ystep - expected[0],
                       (cols - middle[1]) * xstep - expected[1]) > SCENE_ERROR_UM
        score = np.where(far, 0.0, score)
    at, best = _peak(score, middle + np.asarray(expected, float) / step)
    if best < min_score:
        raise NotFound(f"nothing in the image matches the sample (best score {best:.2f}, "
                       f"{min_score:g} needed)")
    row, col = (int(np.clip(round(v), 0, n - 1)) for v, n in zip(at, od.shape))
    index = pieces[row, col]
    if index in boxes and _whole(pieces == index, boxes[index], seen):
        box = boxes[index]
        size = np.array([s.stop - s.start for s in box]) * step
        if np.all(np.abs(size / template.size - 1.0) <= SIZE_TOL):
            dy, dx = (_centre(box) - middle) * step
            return Location(float(dy), float(dx), best,
                            _cut(od, pieces == index, box, xstep, ystep), matched)
    dy, dx = (at - middle) * step
    return Location(float(dy), float(dx), best, None, matched)


def scene_shift(od, xstep: float, ystep: float, scene: Scene, expected=(0.0, 0.0),
                within: float | None = None):
    """``((dy, dx), score)``: where the scene's object is in *od* (µm from the centre).

    The score is that of :func:`match_score` over the part of the field both images show,
    so objects that only one of them reaches do not count against it.  The answer can lie
    outside *od*: what is in view then says the object is not.  *expected* and *within*
    are as for :func:`locate`.
    """
    a, seen_a = _scene_grid(od, xstep, ystep)
    b, seen_b = _scene_grid(scene.od, scene.xstep, scene.ystep)

    def correlate(p, q):
        return fftconvolve(p, q[::-1, ::-1], mode="full")

    norm = correlate(a ** 2, seen_b) + correlate(seen_a, b ** 2)
    score = 2.0 * correlate(a, b) / np.maximum(norm, 1e-6 * norm.max() + 1e-12)
    # Full correlation: index (0, 0) is b shifted by minus its own size.
    dys, dxs = ((np.arange(n) - (n - 1) / 2.0) * SCENE_STEP_UM for n in score.shape)
    dys, dxs = dys + scene.dy, dxs + scene.dx
    rank = norm * (score - SCENE_SCORE_ZERO)
    if within is not None:
        far2 = (dys[:, None] - expected[0]) ** 2 + (dxs[None, :] - expected[1]) ** 2
        rank = rank * np.exp(-0.5 * far2 / within ** 2)
    r, c = np.unravel_index(int(np.argmax(rank)), score.shape)
    return (float(dys[r]), float(dxs[c])), float(score[r, c])


def _scene_grid(od, xstep, ystep):
    """*od* without its background, blurred, on the grid scenes are compared at, and
    which of its pixels were measured (1 or 0)."""
    od = np.asarray(od, float)
    seen = np.isfinite(od)
    od = np.where(seen, np.maximum(od - np.median(od[seen]), 0.0), 0.0)
    od = ndimage.gaussian_filter(od, (SCENE_BLUR_UM / ystep, SCENE_BLUR_UM / xstep))
    h, w = od.shape
    n = [max(1, int(round(size * st / SCENE_STEP_UM))) for size, st in ((h, ystep), (w, xstep))]
    rows = (np.arange(n[0]) - (n[0] - 1) / 2.0) * SCENE_STEP_UM / ystep + (h - 1) / 2.0
    cols = (np.arange(n[1]) - (n[1] - 1) / 2.0) * SCENE_STEP_UM / xstep + (w - 1) / 2.0
    at = np.meshgrid(rows, cols, indexing="ij")
    seen = ndimage.map_coordinates(seen.astype(float), at, order=0, mode="nearest")
    return ndimage.map_coordinates(od, at, order=1, mode="nearest") * seen, seen


def match_score(od, template, xstep: float, ystep: float, seen=None) -> np.ndarray:
    """How well *template*, centred on each pixel of *od*, matches what is there:
    ``2 sum(I T) / (sum(I^2) + sum(T^2))`` over the object and a margin around it.

    *seen* marks the measured pixels (default: all); the others do not count.
    1 is identical.  Unlike a normalised correlation it is lowered by a difference in
    density as well as in shape.  Only the part of the template inside the image counts;
    less than MIN_IN_VIEW of the object there scores 0.
    """
    pad = (int(np.ceil(MARGIN_UM / ystep)), int(np.ceil(MARGIN_UM / xstep)))
    t = np.pad(template, [(p, p) for p in pad])
    r = np.hypot(*np.meshgrid(np.arange(-pad[0], pad[0] + 1) * ystep,
                              np.arange(-pad[1], pad[1] + 1) * xstep, indexing="ij"))
    window = ndimage.binary_dilation(t > 0, structure=r <= MARGIN_UM).astype(float)

    def correlate(image, kernel):
        # "full", then cropped: "same" would centre on the larger array, whichever it is.
        full = fftconvolve(image, kernel[::-1, ::-1], mode="full")
        cy, cx = kernel.shape[0] // 2, kernel.shape[1] // 2
        return full[cy:cy + image.shape[0], cx:cx + image.shape[1]]

    seen = np.ones_like(od) if seen is None else seen.astype(float)
    od = od * seen
    norm = correlate(od ** 2, window) + correlate(seen, t ** 2)
    score = 2.0 * correlate(od, t) / np.maximum(norm, 1e-12)
    score[correlate(seen, t) < MIN_IN_VIEW * t.sum()] = 0.0
    return score


def _peak(score, expected):
    """``((row, col), score)`` of the best peak, to a fraction of a pixel."""
    best = float(score.max())
    peaks = (score == ndimage.maximum_filter(score, size=5)) & (score >= best - SCORE_MARGIN)
    rows, cols = np.nonzero(peaks)
    k = int(np.argmin(np.hypot(rows - expected[0], cols - expected[1])))
    r, c = int(rows[k]), int(cols[k])
    at = np.array([r, c], float)
    if 1 <= r < score.shape[0] - 1:
        at[0] += imaging._parabolic(score[r - 1, c], score[r, c], score[r + 1, c])
    if 1 <= c < score.shape[1] - 1:
        at[1] += imaging._parabolic(score[r, c - 1], score[r, c], score[r, c + 1])
    return at, float(score[r, c])


def _pieces(od, level, open_kernel, close_kernel):
    """Labelled mask and ``{label: box}`` of the pieces that are not specks."""
    pieces, n = ndimage.label(imaging.center_mask(od, level, open_kernel, close_kernel))
    if n == 0:
        return pieces, {}
    area = np.bincount(pieces.ravel())
    area[0] = 0
    boxes = ndimage.find_objects(pieces)
    return pieces, {i + 1: b for i, b in enumerate(boxes)
                    if area[i + 1] >= MIN_AREA * area.max()}


def _centre(box) -> np.ndarray:
    return np.array([(s.start + s.stop - 1) / 2.0 for s in box])


def _whole(piece, box, seen) -> bool:
    """Whether the piece stays clear of the edges of what was measured."""
    return all(s.start > 1 and s.stop < n - 1 for s, n in zip(box, seen.shape)) and \
        not np.any(ndimage.binary_dilation(piece, iterations=2) & ~seen)


def _cut(od, piece, box, xstep, ystep) -> Template:
    """The piece on its own, resampled so its box centre is the middle pixel."""
    # Two pixels beyond the mask, for the object's soft edge.
    piece = ndimage.binary_dilation(piece, iterations=2)
    centre = _centre(box)
    half = [int(np.ceil((s.stop - s.start) / 2.0)) + 3 for s in box]
    rows, cols = np.meshgrid(*(np.arange(-h, h + 1) + c for h, c in zip(half, centre)),
                             indexing="ij")
    image = ndimage.map_coordinates(np.where(piece, np.maximum(od, 0.0), 0.0), [rows, cols],
                                    order=1, cval=0.0)
    size = tuple((s.stop - s.start) * st for s, st in zip(box, (ystep, xstep)))
    return Template(image, xstep, ystep, size)
