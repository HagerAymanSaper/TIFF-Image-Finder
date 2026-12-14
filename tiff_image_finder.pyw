"""
TIFF Image Finder  (v2 - live results)
Find exact and visually similar TIFF images on Windows.

v2.2: folder-name filter (type a word, e.g. عاطف, to search only inside
folders whose name contains it, at any depth).

v2.1: "Repeat / crop" detection - finds the same design repeated/tiled to a
wider or larger size (any scale, any starting point of the repeat), and a
single repeat inside a larger repeated file. Needs opencv-python.

What's new in v2
- LIVE RESULTS: every match appears in the list the moment it is found,
  while the scan keeps running. Earlier matches stay visible.
- Thumbnail preview, filename and full path for every result.
- Live match counter, progress bar and status line.
- Double-click / right-click works while scanning is still running.
- Parallel scanning (several worker threads) + files are scanned while the
  folder walk is still discovering them (no waiting for the file list).
- BUG FIX: the reference file itself is no longer silently excluded.
  (Before, if the reference lived inside a searched folder, testing with
  "the same picture" always gave 0 matches.) It now shows as
  "Reference file", and a checkbox lets you hide it.
- The matching algorithm and scores are unchanged (same pHash + histogram
  formula, same exact-pixel SHA-256 check).

Install:
    py -m pip install --upgrade Pillow ImageHash numpy scipy opencv-python
(or just click 'Install OpenCV now...' inside the app)

Run:
    py tiff_image_finder.py
"""

import csv
import hashlib
import os
import queue
import re
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageOps, ImageTk, ImageFile
import imagehash
import numpy as np

CV2_ERROR = ""
try:
    import cv2
    cv2.setNumThreads(1)       # our own worker threads already run in parallel
    HAVE_CV2 = True
except Exception as _exc:      # OpenCV missing -> repeat mode is disabled
    cv2 = None
    HAVE_CV2 = False
    CV2_ERROR = f"{type(_exc).__name__}: {_exc}"

Image.MAX_IMAGE_PIXELS = None
ImageFile.LOAD_TRUNCATED_IMAGES = False

APP_TITLE = "TIFF Image Finder"
THUMB_SIZE = (72, 72)
ROW_HEIGHT = 80
HASH_SIZE = 16
DEFAULT_THRESHOLD = 65
POLL_MS = 100          # how often the UI picks up new results
MAX_MSGS_PER_POLL = 300


# --------------------------------------------------------------------------
# Image helpers (matching logic identical to v1)
# --------------------------------------------------------------------------
def is_tiff(path: Path) -> bool:
    return path.suffix.lower() in (".tif", ".tiff")


def open_first_frame(path: Path) -> Image.Image:
    """Open first frame/page, apply EXIF orientation, and return RGB image."""
    with Image.open(path) as source:
        source.seek(0)
        image = ImageOps.exif_transpose(source.copy())
        return image if image.mode == "RGB" else image.convert("RGB")


def pixel_digest(image: Image.Image) -> str:
    """SHA-256 of decoded RGB pixels + dimensions (ignores metadata/compression)."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    digest = hashlib.sha256()
    digest.update(f"{rgb.width}x{rgb.height}:RGB:".encode("ascii"))
    band_height = max(1, min(256, 8_000_000 // max(1, rgb.width * 3)))
    for y in range(0, rgb.height, band_height):
        band = rgb.crop((0, y, rgb.width, min(rgb.height, y + band_height)))
        digest.update(band.tobytes())
    return digest.hexdigest()


def make_small(image: Image.Image) -> Image.Image:
    small = image.copy()
    small.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    return small


def visual_features(image: Image.Image, small: Image.Image = None):
    """Return perceptual hash and normalized color histogram."""
    if small is None:
        small = make_small(image)
    phash = imagehash.phash(small, hash_size=HASH_SIZE)
    arr = np.asarray(small, dtype=np.uint8)
    hist_parts = []
    for channel in range(3):
        hist, _ = np.histogram(arr[:, :, channel], bins=16, range=(0, 256))
        hist = hist.astype(np.float32)
        total = float(hist.sum())
        if total:
            hist /= total
        hist_parts.append(hist)
    return phash, np.concatenate(hist_parts)


def similarity_score(ref_hash, ref_hist, candidate_hash, candidate_hist) -> float:
    max_distance = HASH_SIZE * HASH_SIZE
    hash_similarity = 100.0 * (1.0 - (ref_hash - candidate_hash) / max_distance)
    hist_similarity = 100.0 * float(np.minimum(ref_hist, candidate_hist).sum()) / 3.0
    return max(0.0, min(100.0, 0.75 * hash_similarity + 0.25 * hist_similarity))


# --------------------------------------------------------------------------
# Repeat / tile / crop matching (needs OpenCV)
#
# Finds a design inside a larger image that repeats it (e.g. the same fabric
# print repeated across 150 cm), or the other way round (a single repeat
# found inside a larger repeated image), at any scale and any tile offset.
# Method: take the CENTRE of one image as a template and slide it over the
# other one at many scales (normalized cross-correlation, grayscale).
# Using the centre means the match works even if the repeat starts at a
# different point of the pattern.
# --------------------------------------------------------------------------
GRAY_COARSE = 320
GRAY_FINE = 720
REPEAT_FRACTIONS = [0.88 ** i for i in range(21)]     # tile = 100% .. ~8% of width
REPEAT_COARSE_MIN = 0.40                              # worth refining above this


def to_gray(rgb_small: Image.Image, long_side: int, min_short=None, max_long=None):
    """Grayscale, shrunk to `long_side`, but thin strips are kept large enough to search."""
    g = np.asarray(rgb_small.convert("L"))
    h, w = g.shape
    scale = long_side / float(max(h, w))
    if min_short:
        scale = max(scale, min_short / float(min(h, w)))
    if max_long:
        scale = min(scale, max_long / float(max(h, w)))
    scale = min(scale, 1.0)
    if scale < 1.0:
        g = cv2.resize(g, (max(1, int(w * scale)), max(1, int(h * scale))),
                       interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(g)


def gray_coarse(img):
    return to_gray(img, GRAY_COARSE, min_short=72, max_long=1400)


def gray_fine(img):
    return to_gray(img, GRAY_FINE, min_short=160, max_long=3000)


CROP_W, CROP_H = 0.40, 0.30                 # template size as a share of the source
CY_LIST = (0.2, 0.35, 0.5, 0.65, 0.8)        # vertical positions tried (bands!)
VERIFY_CX = (0.15, 0.3, 0.7, 0.85)                       # same band, other horizontal parts


_NONE = (-1.0, 0, 0, 0, 0, 1.0, 1.0)


def _ncc(src_gray, search_gray, f, center=(0.5, 0.5)):
    """
    Best NCC of a crop of src (src scaled so the whole src = f * search width).
    The crop shrinks automatically when the search image is thin (a strip).
    """
    hs, ws = search_gray.shape
    th, tw = src_gray.shape
    scale = f * ws / float(tw)
    cw, ch = tw * CROP_W, th * CROP_H
    fit = min(1.0, 0.9 * ws / (cw * scale), 0.9 * hs / (ch * scale))
    cw, ch = int(cw * fit), int(ch * fit)
    nw, nh = int(round(cw * scale)), int(round(ch * scale))
    if nw < 16 or nh < 16 or nw > ws or nh > hs:
        return _NONE
    x0 = min(max(0, int(tw * center[0]) - cw // 2), tw - cw)
    y0 = min(max(0, int(th * center[1]) - ch // 2), th - ch)
    crop = src_gray[y0:y0 + ch, x0:x0 + cw]
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    tmpl = cv2.resize(crop, (nw, nh), interpolation=interp)
    if float(tmpl.std()) < 4.0:                 # flat area: no information
        return _NONE
    res = cv2.matchTemplate(search_gray, tmpl, cv2.TM_CCOEFF_NORMED)
    res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, mx, _, loc = cv2.minMaxLoc(res)
    # (score, match x, match y, crop x0 in src, crop y0 in src, scale, period)
    return (float(mx), loc[0], loc[1], x0, y0, scale, tw * scale)


def repeat_score(ref_c, ref_f, ref_w, cand_get_f, cand_c, cand_w):
    """
    Returns best NCC (0..1). Tries both directions:
      ref inside candidate  (candidate is a repeated / larger / banded version)
      candidate inside ref  (candidate is a single repeat of a larger ref)
    Works for full repeats, thin strips and partial bands.
    """
    best = -1.0
    cand_f = None
    for direction in (0, 1):
        if direction == 0:
            src_c, srch_c = ref_c, cand_c
            f0 = ref_w / float(cand_w)
        else:
            src_c, srch_c = cand_c, ref_c
            f0 = cand_w / float(ref_w)
        fractions = list(REPEAT_FRACTIONS)
        if 0.06 <= f0 <= 1.0:
            fractions.append(f0)                 # same pixel scale / DPI
        coarse_best, f_best, cy_best = -1.0, 1.0, 0.5
        for f in fractions:
            for cy in CY_LIST:
                v = _ncc(src_c, srch_c, f, (0.5, cy))[0]
                if v > coarse_best:
                    coarse_best, f_best, cy_best = v, f, cy
        if coarse_best < REPEAT_COARSE_MIN:
            continue
        if cand_f is None:
            cand_f = cand_get_f()
        src_f, srch_f = (ref_f, cand_f) if direction == 0 else (cand_f, ref_f)
        for k in range(-5, 6):                   # refine +-10 % in 2 % steps
            ff = f_best * (1.02 ** k)
            main = _ncc(src_f, srch_f, ff, (0.5, cy_best))
            v = main[0]
            if v <= best:
                continue
            # Verification: other horizontal parts of the same band must match
            # too, AND at the position the repeat geometry predicts (same row,
            # shifted by a whole number of tiles). This rejects chance matches.
            tol = max(4.0, 0.015 * srch_f.shape[1])
            checked = 0
            for cx in VERIFY_CX:
                o = _ncc(src_f, srch_f, ff, (cx, cy_best))
                if o is _NONE:                   # flat / unusable crop: no information
                    continue
                checked += 1
                v = min(v, o[0])
                if True:
                    sc, period = main[5], main[6]
                    dx = o[1] - main[1] - (o[3] - main[3]) * sc
                    dy = o[2] - main[2] - (o[4] - main[4]) * sc
                    dxm = dx % period
                    if abs(dy) > tol or min(dxm, period - dxm) > tol:
                        v = -1.0
                if v <= best:
                    break
            if checked == 0 or (checked == 1 and v < 0.92):
                continue                         # too little evidence: do not trust
            if v > best:
                best = v
    return best


# --------------------------------------------------------------------------
# Folder-name filter (like typing a word in Windows search)
# --------------------------------------------------------------------------
_AR_DIACRITICS = re.compile("[\u064B-\u065F\u0670\u0640]")      # tashkeel + tatweel
_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})


def norm_text(text: str) -> str:
    """Case-insensitive, and forgiving for Arabic (alef forms, ya, diacritics)."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return _AR_DIACRITICS.sub("", text).translate(_AR_MAP)


def parse_terms(text: str):
    """'عاطف, ahmed' -> ['عاطف', 'ahmed'] (any word may match)."""
    parts = re.split(r"[,;\u060C\u061B\n]+", text or "")
    return [norm_text(t.strip()) for t in parts if t.strip()]


def name_matches(name: str, terms) -> bool:
    n = norm_text(name)
    return any(t in n for t in terms)


def walk_tiffs(roots, terms=None, match_files=False, stop=None):
    """
    Yield every TIFF under `roots`. With `terms`, only TIFFs located inside a
    folder whose NAME contains a term (at any depth below the chosen folder,
    or the chosen folder itself) are yielded. Everything inside a matching
    folder is included. With match_files=True a TIFF whose own file name
    contains a term is also included.
    """
    for root in roots:
        root = os.path.normpath(str(root))
        base = (not terms) or name_matches(os.path.basename(root), terms)
        flags = {root: base}
        for current, dirs, files in os.walk(root):
            if stop is not None and stop.is_set():
                return
            dirs[:] = [d for d in dirs if not d.startswith("$")]
            here = flags.pop(os.path.normpath(current), base)
            for d in dirs:
                flags[os.path.normpath(os.path.join(current, d))] = (
                    here or name_matches(d, terms))
            for filename in files:
                if not is_tiff(Path(filename)):
                    continue
                if here or (match_files and name_matches(filename, terms)):
                    yield Path(current) / filename


def find_matching_folders(roots, terms, stop, out_list, limit=3000):
    """Collect the top-most folders whose name matches (for the preview window)."""
    for root in roots:
        root = os.path.normpath(str(root))
        flags = {root: name_matches(os.path.basename(root), terms)}
        if flags[root]:
            out_list.append(root)
        for current, dirs, _files in os.walk(root):
            if stop.is_set() or len(out_list) >= limit:
                return
            dirs[:] = [d for d in dirs if not d.startswith("$")]
            here = flags.pop(os.path.normpath(current), False)
            for d in dirs:
                full = os.path.normpath(os.path.join(current, d))
                hit = name_matches(d, terms)
                if hit and not here:
                    out_list.append(full)
                flags[full] = here or hit


def build_repeat_ref(image: Image.Image):
    small = make_small(image)
    return {"coarse": gray_coarse(small), "fine": gray_fine(small), "width": image.width}


def same_file(a, b) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
    except Exception:
        return False


def open_in_os(path: Path):
    if hasattr(os, "startfile"):
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# --------------------------------------------------------------------------
# Scan engine (no GUI code -> thread safe, testable)
# --------------------------------------------------------------------------
class ScanEngine:
    """
    Pipeline:  walker thread --paths--> N worker threads --messages--> UI queue

    Messages put on `out`:
        ("found", n_files_discovered, walk_finished)
        ("match", record_dict)             # record has a PIL 'thumb'
        ("tick", n_checked, n_errors)      # sent every few files
        ("done", stopped, n_checked, n_errors, n_discovered)
    """

    def __init__(self, roots, ref_path, ref_digest, ref_size, ref_hash, ref_hist,
                 threshold, skip_reference, out, stop_event, workers=None,
                 repeat_ref=None, folder_terms=None, match_files=False):
        self.roots = roots
        self.ref_path = ref_path
        self.ref_digest = ref_digest
        self.ref_size = ref_size
        self.ref_hash = ref_hash
        self.ref_hist = ref_hist
        self.threshold = threshold
        self.skip_reference = skip_reference
        self.repeat_ref = repeat_ref if HAVE_CV2 else None   # dict or None
        self.folder_terms = folder_terms or []
        self.match_files = match_files
        self.out = out
        self.stop = stop_event
        self.n_workers = workers or min(6, max(2, (os.cpu_count() or 2)))
        self.paths = queue.Queue(maxsize=self.n_workers * 8)
        self.walk_finished = threading.Event()
        self.lock = threading.Lock()
        self.discovered = 0
        self.checked = 0
        self.errors = 0

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    # -- internals ---------------------------------------------------------
    def _run(self):
        walker = threading.Thread(target=self._walk, daemon=True)
        walker.start()
        workers = [threading.Thread(target=self._work, daemon=True) for _ in range(self.n_workers)]
        for w in workers:
            w.start()
        walker.join()
        for w in workers:
            w.join()
        self.out.put(("done", self.stop.is_set(), self.checked, self.errors, self.discovered))

    def _put_path(self, item):
        while not self.stop.is_set():
            try:
                self.paths.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def _walk(self):
        seen = set()
        try:
            for p in walk_tiffs(self.roots, self.folder_terms, self.match_files, self.stop):
                if self.stop.is_set():
                    return
                key = os.path.normcase(os.path.abspath(str(p)))
                if key in seen:
                    continue
                seen.add(key)
                if self.skip_reference and same_file(p, self.ref_path):
                    continue
                if not self._put_path(p):
                    return
                with self.lock:
                    self.discovered += 1
                    n = self.discovered
                if n % 25 == 0:
                    self.out.put(("found", n, False))
        finally:
            self.out.put(("found", self.discovered, True))
            self.walk_finished.set()                 # workers stop once the queue is empty

    def _work(self):
        while True:
            try:
                path = self.paths.get(timeout=0.2)
            except queue.Empty:
                if self.stop.is_set() or (self.walk_finished.is_set() and self.paths.empty()):
                    return
                continue
            if self.stop.is_set():
                return
            ok = True
            try:
                record = self._process(path)
                if record:
                    self.out.put(("match", record))
            except Exception:
                ok = False
            with self.lock:
                self.checked += 1
                if not ok:
                    self.errors += 1
                checked, errors = self.checked, self.errors
            if checked % 3 == 0:
                self.out.put(("tick", checked, errors))

    def _repeat_check(self, image, small):
        r = self.repeat_ref
        cand_c = gray_coarse(small)
        v = repeat_score(r["coarse"], r["fine"], r["width"],
                         lambda: gray_fine(small), cand_c, image.width)
        score = round(100.0 * v, 1)
        if score >= self.threshold:
            return min(score, 100.0), "Repeat / crop"
        return None

    def _process(self, path: Path):
        image = open_first_frame(path)
        try:
            is_ref = same_file(path, self.ref_path)
            exact = False
            # Digest includes dimensions, so it can only match same-size images.
            if (image.width, image.height) == self.ref_size:
                exact = pixel_digest(image) == self.ref_digest
            small = None
            if exact:
                score = 100.0
                match_type = "Reference file" if is_ref else "Exact pixels"
            else:
                small = make_small(image)
                c_hash, c_hist = visual_features(image, small)
                score = similarity_score(self.ref_hash, self.ref_hist, c_hash, c_hist)
                match_type = "Visual"
                if score < self.threshold:
                    rep = self._repeat_check(image, small) if self.repeat_ref else None
                    if rep is None:
                        return None
                    score, match_type = rep
            if small is None:
                small = make_small(image)
            thumb = small.copy()
            thumb.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
            return {
                "type": match_type,
                "score": round(score, 1),
                "dimensions": f"{image.width} × {image.height}",
                "name": path.name,
                "path": str(path),
                "thumb": thumb,
            }
        finally:
            image.close()   # release the full-resolution image right away


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class TIFFImageFinder:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1100x760")
        self.root.minsize(860, 600)

        self.reference_path = None
        self.reference_digest = None
        self.reference_size = None
        self.reference_hash = None
        self.reference_hist = None
        self.reference_repeat = None
        self.scan_roots = []
        self.filter_terms = []
        self.results = []
        self.item_paths = {}        # tree iid -> path
        self.thumbnail_refs = {}    # tree iid -> PhotoImage (keep alive)
        self.scanning = False
        self.msgs = queue.Queue()
        self.stop_event = threading.Event()
        self.discovered = 0
        self.walk_done = False
        self.match_count = 0

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="TIFF Image Finder", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Find the same picture under a different name, or visually similar TIFF images.",
        ).pack(anchor="w", pady=(2, 12))

        ref_frame = ttk.LabelFrame(outer, text="1. Reference picture", padding=10)
        ref_frame.pack(fill="x", pady=(0, 8))
        ref_row = ttk.Frame(ref_frame)
        ref_row.pack(fill="x")
        ttk.Button(ref_row, text="Choose reference TIFF…", command=self.choose_reference).pack(side="left")
        self.ref_label = ttk.Label(ref_row, text="No reference selected", wraplength=760)
        self.ref_label.pack(side="left", padx=10, fill="x", expand=True)

        folder_frame = ttk.LabelFrame(outer, text="2. Folders to search (subfolders are included)", padding=10)
        folder_frame.pack(fill="x", pady=(0, 8))
        folder_row = ttk.Frame(folder_frame)
        folder_row.pack(fill="x")
        ttk.Button(folder_row, text="Add folder…", command=self.add_folder).pack(side="left")
        ttk.Button(folder_row, text="Remove selected", command=self.remove_folder).pack(side="left", padx=6)
        ttk.Button(folder_row, text="Clear", command=self.clear_folders).pack(side="left")
        self.folder_list = tk.Listbox(folder_frame, height=3, selectmode="extended")
        self.folder_list.pack(fill="x", pady=(8, 0))

        filt = ttk.Frame(folder_frame)
        filt.pack(fill="x", pady=(8, 0))
        ttk.Label(filt, text="Only folders whose name contains:").pack(side="left")
        self.name_filter = tk.StringVar()
        self.filter_entry = ttk.Entry(filt, textvariable=self.name_filter, width=28)
        self.filter_entry.pack(side="left", padx=6)
        self.filter_entry.bind("<Return>", lambda e: self.start_scan())
        ttk.Button(filt, text="✕", width=3,
                   command=lambda: self.name_filter.set("")).pack(side="left")
        self.match_files = tk.BooleanVar(value=False)
        ttk.Checkbutton(filt, text="also match file names",
                        variable=self.match_files).pack(side="left", padx=10)
        ttk.Button(filt, text="Show matching folders…",
                   command=self.show_matching_folders).pack(side="left")
        ttk.Label(folder_frame, foreground="#555",
                  text="Type a word (several words separated by a comma = any of them). "
                       "Searches every subfolder of the folders above; leave empty to search everything."
                  ).pack(anchor="w", pady=(4, 0))

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(2, 4))
        ttk.Label(controls, text="Visual similarity threshold:").pack(side="left")
        self.threshold = tk.IntVar(value=DEFAULT_THRESHOLD)
        ttk.Scale(
            controls, from_=30, to=95, orient="horizontal",
            variable=self.threshold, length=220
        ).pack(side="left", padx=8)
        self.threshold_label = ttk.Label(controls, text=f"{DEFAULT_THRESHOLD}%")
        self.threshold_label.pack(side="left")
        self.threshold.trace_add("write", self._update_threshold_label)
        self.scan_button = ttk.Button(controls, text="Scan TIFF files", command=self.start_scan)
        self.scan_button.pack(side="left", padx=(18, 6))
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop_scan, state="disabled")
        self.stop_button.pack(side="left")
        ttk.Button(controls, text="Export CSV…", command=self.export_csv).pack(side="right")

        opts = ttk.Frame(outer)
        opts.pack(fill="x", pady=(0, 6))
        self.skip_ref = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Hide the reference file itself from results",
                        variable=self.skip_ref).pack(side="left")
        self.find_repeats = tk.BooleanVar(value=HAVE_CV2)
        self.repeat_cb = ttk.Checkbutton(
            opts, variable=self.find_repeats,
            text="Also find repeated / tiled / cropped versions of the design (slower)")
        self.repeat_cb.pack(side="left", padx=(20, 0))
        self.install_btn = ttk.Button(opts, text="Install OpenCV now…", command=self.install_opencv)
        self.cv_note = ttk.Label(opts, text="", foreground="#b00020")
        if not HAVE_CV2:
            self.repeat_cb.state(["disabled"])
            self.install_btn.pack(side="left", padx=8)
            self.cv_note.config(text="Repeat detection needs OpenCV.")
            self.cv_note.pack(side="left")

        self.progress = ttk.Progressbar(outer, mode="determinate")
        self.progress.pack(fill="x")
        status_row = ttk.Frame(outer)
        status_row.pack(fill="x", pady=(4, 8))
        self.status = ttk.Label(status_row, text="Choose a reference TIFF and at least one search folder.")
        self.status.pack(side="left")
        self.counter = ttk.Label(status_row, text="Matches: 0", font=("Segoe UI", 10, "bold"))
        self.counter.pack(side="right")

        results_frame = ttk.LabelFrame(outer, text="3. Matches (appear live while scanning)", padding=6)
        results_frame.pack(fill="both", expand=True)

        style = ttk.Style()
        style.configure("Results.Treeview", rowheight=ROW_HEIGHT)

        columns = ("type", "score", "dimensions", "name", "path")
        self.tree = ttk.Treeview(results_frame, columns=columns, show="tree headings",
                                 style="Results.Treeview", height=8)
        self.tree.heading("#0", text="Preview")
        self.tree.heading("type", text="Match")
        self.tree.heading("score", text="Similarity")
        self.tree.heading("dimensions", text="Dimensions")
        self.tree.heading("name", text="Filename")
        self.tree.heading("path", text="Full path")
        self.tree.column("#0", width=92, stretch=False, anchor="center")
        self.tree.column("type", width=105, anchor="center", stretch=False)
        self.tree.column("score", width=80, anchor="center", stretch=False)
        self.tree.column("dimensions", width=110, anchor="center", stretch=False)
        self.tree.column("name", width=200)
        self.tree.column("path", width=500)
        yscroll = ttk.Scrollbar(results_frame, orient="vertical", command=self.tree.yview)
        xscroll = ttk.Scrollbar(results_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        results_frame.rowconfigure(0, weight=1)
        results_frame.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self.open_selected)
        self.tree.bind("<Button-3>", self.show_context_menu)

        self.context_menu = tk.Menu(self.root, tearoff=0)
        self.context_menu.add_command(label="Open image", command=self.open_selected)
        self.context_menu.add_command(label="Open containing folder", command=self.open_containing_folder)

        ttk.Label(outer, text="Double-click a result to open it (works during scanning). "
                              "Only .tif and .tiff files are scanned.").pack(anchor="w", pady=(6, 0))

    # -- small UI helpers --------------------------------------------------
    def _update_threshold_label(self, *_):
        self.threshold_label.config(text=f"{int(self.threshold.get())}%")

    def choose_reference(self):
        path = filedialog.askopenfilename(
            title="Choose reference TIFF",
            filetypes=[("TIFF images", "*.tif *.tiff"), ("All files", "*.*")]
        )
        if not path:
            return
        try:
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            image = open_first_frame(Path(path))
            digest = pixel_digest(image)
            phash, hist = visual_features(image)
            size = (image.width, image.height)
            repeat_ref = build_repeat_ref(image) if HAVE_CV2 else None
            image.close()
        except Exception as exc:
            messagebox.showerror("Cannot open reference", f"{exc}")
            return
        finally:
            self.root.config(cursor="")
        self.reference_path = Path(path)
        self.reference_digest = digest
        self.reference_size = size
        self.reference_hash = phash
        self.reference_hist = hist
        self.reference_repeat = repeat_ref
        self.ref_label.config(text=path)

    def install_opencv(self):
        if not messagebox.askyesno(
                "Install OpenCV",
                "This installs 'opencv-python' into the Python that is running this app:\n\n"
                f"{sys.executable}\n\nContinue? (needs internet, takes about a minute)"):
            return
        self.install_btn.config(state="disabled")
        self.cv_note.config(text="Installing OpenCV… please wait", foreground="#444")
        result = {}

        def run():
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--upgrade", "opencv-python"],
                    capture_output=True, text=True, timeout=900)
                result["ok"] = proc.returncode == 0
                result["log"] = (proc.stdout + "\n" + proc.stderr)[-1500:]
            except Exception as exc:
                result["ok"], result["log"] = False, str(exc)

        threading.Thread(target=run, daemon=True).start()

        def wait():
            if not result:
                self.root.after(500, wait)
                return
            self.install_btn.config(state="normal")
            if result["ok"] and self._try_enable_cv2():
                messagebox.showinfo("OpenCV ready", "OpenCV installed. Repeat detection is now enabled.")
            else:
                self.cv_note.config(text="OpenCV install/import failed.", foreground="#b00020")
                messagebox.showerror(
                    "OpenCV problem",
                    f"Python used: {sys.executable}\n\nImport error: {CV2_ERROR or 'n/a'}\n\n"
                    f"{result.get('log', '')}")
        self.root.after(500, wait)

    def _try_enable_cv2(self):
        """Import OpenCV after installing it, without restarting the app."""
        global cv2, HAVE_CV2, CV2_ERROR
        import importlib
        importlib.invalidate_caches()
        try:
            import cv2 as _cv2
            _cv2.setNumThreads(1)
        except Exception as exc:
            CV2_ERROR = f"{type(exc).__name__}: {exc}"
            return False
        cv2, HAVE_CV2, CV2_ERROR = _cv2, True, ""
        self.repeat_cb.state(["!disabled"])
        self.find_repeats.set(True)
        self.install_btn.pack_forget()
        self.cv_note.pack_forget()
        if self.reference_path:                       # rebuild for the chosen reference
            try:
                image = open_first_frame(self.reference_path)
                self.reference_repeat = build_repeat_ref(image)
                image.close()
            except Exception:
                self.reference_repeat = None
        return True

    def show_matching_folders(self):
        terms = parse_terms(self.name_filter.get())
        roots = [self.folder_list.get(i) for i in range(self.folder_list.size())]
        if not terms:
            messagebox.showinfo("Type a word", "Type a word in the box first.")
            return
        if not roots:
            messagebox.showinfo("Folders needed", "Add at least one folder to search.")
            return
        win = tk.Toplevel(self.root)
        win.title("Matching folders")
        win.geometry("760x420")
        info = ttk.Label(win, text="Searching folder names…")
        info.pack(anchor="w", padx=8, pady=6)
        box = tk.Listbox(win)
        box.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        found, stop, done = [], threading.Event(), threading.Event()

        def work():
            try:
                find_matching_folders(roots, terms, stop, found)
            finally:
                done.set()
        threading.Thread(target=work, daemon=True).start()
        shown = [0]

        def refresh():
            while shown[0] < len(found):
                box.insert("end", found[shown[0]])
                shown[0] += 1
            n = len(found)
            if done.is_set():
                info.config(text=f"{n} matching folder(s) (everything inside them is searched). "
                                 "Double-click to open." if n else "No folder name contains that word.")
            else:
                info.config(text=f"Searching folder names… {n} found so far")
                if win.winfo_exists():
                    win.after(200, refresh)
        refresh()
        box.bind("<Double-1>", lambda e: box.curselection() and open_in_os(Path(box.get(box.curselection()[0]))))
        win.protocol("WM_DELETE_WINDOW", lambda: (stop.set(), win.destroy()))

    def add_folder(self):
        folder = filedialog.askdirectory(title="Choose folder to search")
        if folder:
            p = str(Path(folder))
            existing = [self.folder_list.get(i) for i in range(self.folder_list.size())]
            if p not in existing:
                self.folder_list.insert("end", p)

    def remove_folder(self):
        for index in reversed(list(self.folder_list.curselection())):
            self.folder_list.delete(index)

    def clear_folders(self):
        self.folder_list.delete(0, "end")

    # -- scanning ----------------------------------------------------------
    def start_scan(self):
        if self.scanning:
            return
        if not self.reference_path:
            messagebox.showinfo("Reference needed", "Choose the reference TIFF first.")
            return
        roots = [Path(self.folder_list.get(i)) for i in range(self.folder_list.size())]
        if not roots:
            messagebox.showinfo("Folders needed", "Add at least one folder to search.")
            return
        self.scan_roots = roots
        self.filter_terms = parse_terms(self.name_filter.get())
        self.results = []
        self.item_paths.clear()
        self.thumbnail_refs.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.msgs = queue.Queue()          # fresh queue: no stale messages
        self.stop_event = threading.Event()
        self.discovered = 0
        self.walk_done = False
        self.match_count = 0
        self.counter.config(text="Matches: 0")
        self.scan_button.config(state="disabled")
        self.stop_button.config(state="normal")
        self.progress.configure(maximum=1, value=0)
        self.status.config(text="Scanning… discovering TIFF files"
                           + (f"  [folder filter: {self.name_filter.get().strip()}]"
                              if self.filter_terms else ""))
        self.scanning = True

        engine = ScanEngine(
            roots=roots,
            ref_path=self.reference_path,
            ref_digest=self.reference_digest,
            ref_size=self.reference_size,
            ref_hash=self.reference_hash,
            ref_hist=self.reference_hist,
            threshold=int(self.threshold.get()),   # read once, on the UI thread
            skip_reference=bool(self.skip_ref.get()),
            repeat_ref=self.reference_repeat if (HAVE_CV2 and self.find_repeats.get()) else None,
            folder_terms=self.filter_terms,
            match_files=bool(self.match_files.get()),
            out=self.msgs,
            stop_event=self.stop_event,
        )
        engine.start()
        self.root.after(POLL_MS, self._poll)

    def stop_scan(self):
        self.stop_event.set()
        self.status.config(text="Stopping after the current files…")

    def _poll(self):
        """Runs on the UI thread: pull messages and update the window."""
        checked = errors = None
        done = None
        for _ in range(MAX_MSGS_PER_POLL):
            try:
                msg = self.msgs.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "match":
                self._add_result(msg[1])          # appears immediately
            elif kind == "found":
                self.discovered, self.walk_done = msg[1], msg[2]
            elif kind == "tick":
                checked, errors = msg[1], msg[2]
            elif kind == "done":
                done = msg
                break

        if checked is not None:
            total = max(self.discovered, checked, 1)
            self.progress.configure(maximum=total, value=checked)
            discovering = "" if self.walk_done else " (still discovering files…)"
            self.status.config(
                text=f"Checked {checked:,}/{total:,}{discovering} • "
                     f"Unreadable/skipped: {errors:,}")

        if done:
            self._finish_scan(*done[1:])
        else:
            self.root.after(POLL_MS, self._poll)

    def _add_result(self, rec):
        thumb = rec.pop("thumb", None)
        photo = ImageTk.PhotoImage(thumb) if thumb is not None else None
        iid = str(len(self.results))
        self.results.append(rec)
        self.item_paths[iid] = rec["path"]
        kwargs = {"image": photo} if photo else {}
        self.tree.insert("", "end", iid=iid, values=(
            rec["type"], f'{rec["score"]:.1f}%', rec["dimensions"], rec["name"], rec["path"]
        ), **kwargs)
        if photo:
            self.thumbnail_refs[iid] = photo
        self.match_count += 1
        self.counter.config(text=f"Matches: {self.match_count:,}")

    def _finish_scan(self, stopped, checked, errors, discovered):
        # Re-order in place (best first). Nothing is deleted/re-created, so
        # the user's selection and thumbnails stay intact.
        order = sorted(
            range(len(self.results)),
            key=lambda i: (self.results[i]["type"] == "Visual",
                           -self.results[i]["score"], self.results[i]["path"].lower()))
        for pos, i in enumerate(order):
            self.tree.move(str(i), "", pos)
        self.progress.configure(maximum=max(discovered, 1), value=checked)
        self.scanning = False
        self.scan_button.config(state="normal")
        self.stop_button.config(state="disabled")
        if not stopped and discovered == 0 and self.filter_terms:
            self.status.config(text="No TIFF files found inside folders matching "
                                    f"“{self.name_filter.get().strip()}”. "
                                    "Try “Show matching folders…” to check the word.")
            return
        prefix = "Scan stopped. " if stopped else "Scan complete. "
        self.status.config(
            text=f"{prefix}{len(self.results):,} match(es) from {checked:,} TIFF file(s). "
                 f"{errors:,} file(s) could not be read.")

    # -- results interaction ----------------------------------------------
    def _selected_path(self):
        selected = self.tree.selection()
        if not selected:
            return None
        p = self.item_paths.get(selected[0])
        return Path(p) if p else None

    def open_selected(self, _event=None):
        path = self._selected_path()
        if path and path.exists():
            try:
                open_in_os(path)
            except Exception as exc:
                messagebox.showerror("Open failed", str(exc))

    def open_containing_folder(self):
        path = self._selected_path()
        if path and path.exists():
            try:
                open_in_os(path.parent)
            except Exception as exc:
                messagebox.showerror("Open failed", str(exc))

    def show_context_menu(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.context_menu.tk_popup(event.x_root, event.y_root)

    def export_csv(self):
        if not self.results:
            messagebox.showinfo("No results", "There are no matches to export yet.")
            return
        path = filedialog.asksaveasfilename(
            title="Save search results",
            defaultextension=".csv",
            filetypes=[("CSV file", "*.csv")]
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(
                    f, fieldnames=["type", "score", "dimensions", "name", "path"])
                writer.writeheader()
                writer.writerows(list(self.results))
            messagebox.showinfo("Export complete", f"Saved results to:\n{path}")
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc))

    def _on_close(self):
        self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except Exception:
        pass
    TIFFImageFinder(root)
    root.mainloop()


if __name__ == "__main__":
    main()
