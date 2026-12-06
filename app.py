"""
Manga / Book -> Script web app (production-ready for a small free VM).

Local dev:   python app.py
Production:  gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 --timeout 300 app:app
             (keep -w 1: job state lives in this process's memory)
"""
import io
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory

import ocr_engine

# ---------- limits (protect a small free server) ----------
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", 100))
MAX_PAGES_PER_JOB = int(os.environ.get("MAX_PAGES_PER_JOB", 60))
MAX_PENDING_PAGES = int(os.environ.get("MAX_PENDING_PAGES", 150))  # across all users
MAX_UNZIPPED_MB = 400
JOB_TTL_SECONDS = int(os.environ.get("JOB_TTL_SECONDS", 2 * 3600))
MAX_IMAGE_PIXELS = 40_000_000  # reject absurdly large scans (RAM guard)

app = Flask(__name__, template_folder=".")  # index.html sits next to app.py (easy to upload from a phone)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024

JOBS_DIR = Path(os.environ.get("JOBS_DIR", "jobs"))
JOBS_DIR.mkdir(exist_ok=True)

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

JOBS = {}
LOCK = threading.Lock()
# EasyOCR is heavy and not thread-safe: one page at a time.
EXECUTOR = ThreadPoolExecutor(max_workers=1)


def natural_key(name):
    """page_2 sorts before page_10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def collect_images(files):
    """Return [(name, bytes)] from uploaded images and/or .zip archives."""
    pages = []
    for f in files:
        name = Path(f.filename).name
        ext = Path(name).suffix.lower()
        data = f.read()
        if ext == ".zip":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if sum(i.file_size for i in infos) > MAX_UNZIPPED_MB * 1024 * 1024:
                    raise ValueError("ZIP is too large when unpacked")
                for info in infos:
                    n = Path(info.filename).name
                    if Path(n).suffix.lower() in IMAGE_EXT and not n.startswith("."):
                        pages.append((n, z.read(info)))
        elif ext in IMAGE_EXT:
            pages.append((name, data))
    pages.sort(key=lambda p: natural_key(p[0]))
    return pages


def pending_pages():
    return sum(j["total"] - j["done"] for j in JOBS.values() if j["status"] != "done")


def run_job(job_id, pages):
    job = JOBS[job_id]
    job["status"] = "running"
    for i, (name, data) in enumerate(pages):
        page = job["pages"][i]
        page["status"] = "running"
        try:
            debug_file = JOBS_DIR / f"{job_id}_{i}.jpg"
            page["dialogues"] = ocr_engine.extract_dialogues(data, debug_file)
            page["debug"] = f"/debug/{job_id}_{i}.jpg"
            page["status"] = "done"
        except Exception as e:  # keep going if one page is bad
            page["status"] = "error"
            page["error"] = str(e)
        job["done"] += 1
    job["status"] = "done"
    job["finished_at"] = time.time()


def cleanup_loop():
    """Delete finished jobs (and their debug images) after JOB_TTL_SECONDS."""
    while True:
        time.sleep(300)
        cutoff = time.time() - JOB_TTL_SECONDS
        with LOCK:
            for job_id in [k for k, j in JOBS.items() if j.get("finished_at", now_far()) < cutoff]:
                del JOBS[job_id]
        for f in JOBS_DIR.glob("*.jpg"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass


def now_far():
    return float("inf")


threading.Thread(target=cleanup_loop, daemon=True).start()


@app.route("/")
def index():
    return render_template("index.html", max_pages=MAX_PAGES_PER_JOB, max_mb=MAX_UPLOAD_MB)


@app.get("/healthz")
def healthz():
    return "ok"


@app.post("/api/jobs")
def create_job():
    try:
        pages = collect_images(request.files.getlist("files"))
    except (zipfile.BadZipFile, ValueError) as e:
        return jsonify(error=f"Could not read the upload: {e}"), 400

    if not pages:
        return jsonify(error="No images found. Upload JPG, PNG or WEBP files, or a ZIP of them."), 400
    if len(pages) > MAX_PAGES_PER_JOB:
        return jsonify(error=f"Too many pages ({len(pages)}). The limit is {MAX_PAGES_PER_JOB} per upload."), 400
    if pending_pages() + len(pages) > MAX_PENDING_PAGES:
        return jsonify(error="The server is busy right now. Please try again in a few minutes."), 503

    job_id = uuid.uuid4().hex[:12]
    with LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "status": "queued",
            "total": len(pages),
            "done": 0,
            "pages": [{"name": n, "status": "waiting", "dialogues": [], "debug": None}
                      for n, _ in pages],
        }
    EXECUTOR.submit(run_job, job_id, pages)
    return jsonify(id=job_id, total=len(pages))


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify(error="This job expired. Upload your pages again."), 404
    return jsonify(job)


@app.get("/debug/<path:filename>")
def debug_image(filename):
    return send_from_directory(JOBS_DIR, filename)


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
