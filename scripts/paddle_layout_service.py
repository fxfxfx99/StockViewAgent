"""Loopback PP-StructureV3 service for StockViewAgent's public filing parser.

Run with the dedicated Python environment, never with the application backend.
The only accepted input is a base64 PDF, not an arbitrary file path or URL.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
import json
import logging
import math
import multiprocessing
import os
from pathlib import Path
import signal
import time

from fastapi import FastAPI, HTTPException, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware

PORT = 17861
VERSION = "PP-StructureV3-3.8.0-cpu-v1"
MAX_FILE = 30 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 2048
MAX_PAGES = 10
LOG = logging.getLogger("uvicorn.error")
MODELS = {
    "layout_detection": "PP-DocLayout-M",
    "text_detection": "PP-OCRv5_mobile_det",
    "text_recognition": "PP-OCRv5_mobile_rec",
    "table_classification": "PP-LCNet_x1_0_table_cls",
    "wired_table_structure_recognition": "SLANet_plus",
    "wireless_table_structure_recognition": "SLANet_plus",
    "wired_table_cells_detection": "RT-DETR-L_wired_table_cell_det",
    "wireless_table_cells_detection": "RT-DETR-L_wireless_table_cell_det",
    "table_orientation_classify": "PP-LCNet_x1_0_doc_ori",
}


def pipeline():
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    root = Path(os.environ["PADDLE_PDX_CACHE_HOME"]) / "official_models"
    options = {}
    for role, name in MODELS.items():
        path = root / name
        if not (path / "inference.yml").is_file():
            raise FileNotFoundError(f"Missing local Paddle model {name}")
        options[role + "_model_dir"] = str(path)
        options[role + "_model_name"] = name
    from paddleocr import PPStructureV3
    from paddlex.inference import load_pipeline_config

    config = load_pipeline_config("PP-StructureV3")
    # Apple Silicon benefits from ONNX Runtime for layout and text models.
    # Keep the recurrent table structure models in their native Paddle engine.
    for node in [config["SubModules"]["LayoutDetection"],
                 config["SubPipelines"]["GeneralOCR"]]:
        node["engine"] = "onnxruntime"
        node["engine_config"] = {"onnxruntime": {"intra_op_num_threads": 3, "inter_op_num_threads": 1,
                                                  "log_severity_level": 3}}
    return PPStructureV3(paddlex_config=config,
        device="cpu", cpu_threads=4, enable_mkldnn=False,
        use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
        use_table_recognition=True, use_seal_recognition=False, use_region_detection=False,
        use_formula_recognition=False, use_chart_recognition=False,
        text_recognition_batch_size=16, **options,
    )


def render(pdf_page):
    import numpy as np
    # Bound raster memory even if the PDF advertises unusual physical dimensions.
    side = max(pdf_page.get_size())
    if not math.isfinite(side) or side < 1 or side > 20000:
        raise ValueError("Invalid PDF dimensions")
    bitmap = pdf_page.render(scale=min(2.0, 1850 / side))
    try:
        return np.ascontiguousarray(bitmap.to_numpy()).copy()
    finally:
        bitmap.close()


def predict(model, raw):
    import pypdfium2 as pdfium
    started = time.monotonic()
    try:
        document = pdfium.PdfDocument(raw)
    except pdfium.PdfiumError as exc:
        raise ValueError("Invalid PDF") from exc
    output = []
    try:
        if not 1 <= len(document) <= MAX_PAGES:
            raise ValueError("Expected 1 to 10 pages")
        for idx in range(len(document)):
            page = document[idx]
            try:
                pixels = render(page)
            finally:
                page.close()
            result, = model.predict(pixels, use_table_orientation_classify=False,
                                    use_e2e_wired_table_rec_model=True)
            blocks = [{"block_label": block.label, "block_content": block.content}
                      for block in result["parsing_res_list"] if isinstance(block.content, str)]
            output.append({"prunedResult": {"parsing_res_list": blocks}})
    finally:
        document.close()
    LOG.info("Processed %d pages in %.2fs", len(output), time.monotonic() - started)
    return {"errorCode": 0, "result": {"layoutParsingResults": output}}


async def read_pdf(request):
    if request.headers.get("origin") or request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(403, "Only local JSON clients are accepted")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "File too large")
        data.extend(chunk)
    try:
        body = json.loads(data)
        if not isinstance(body, dict) or type(body.get("fileType")) is not int or body["fileType"] != 0:
            raise ValueError()
        raw = base64.b64decode(body["file"], validate=True)
        if not raw.startswith(b"%PDF-") or len(raw) > MAX_FILE:
            raise ValueError()
        return raw
    except (TypeError, KeyError, ValueError, binascii.Error, RecursionError) as exc:
        raise HTTPException(400, "Expected a base64 encoded PDF") from exc


_model = None


def process_pdf(raw):
    global _model
    # Limit native work to less than the loopback client's read timeout.
    # This alarm runs only in the disposable macOS worker. If the native
    # engine stalls, BrokenProcessPool lets the next request start cleanly.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(400)
    try:
        if _model is None:
            _model = pipeline()
        return predict(_model, raw)
    finally:
        signal.alarm(0)


def retire():
    if app.state.pool is not None:
        app.state.pool.shutdown(wait=False, cancel_futures=True)
        app.state.pool = None


@asynccontextmanager
async def lifespan(app):
    app.state.pool = None
    app.state.busy = False
    app.state.timer = None
    try:
        yield
    finally:
        if app.state.timer:
            app.state.timer.cancel()
        retire()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.get("/health")
async def health():
    return {"ready": True, "version": VERSION, "busy": app.state.busy, "worker": app.state.pool is not None}


@app.post("/layout-parsing")
async def parse(request: Request):
    if app.state.busy:
        raise HTTPException(503, "Layout parser is busy")
    app.state.busy = True
    try:
        async with asyncio.timeout(20):
            raw = await read_pdf(request)
        if app.state.timer:
            app.state.timer.cancel()
        # Run native PDF decoding in a separate, disposable model process.
        if app.state.pool is None:
            app.state.pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
        return await asyncio.get_running_loop().run_in_executor(app.state.pool, process_pdf, raw)
    except BrokenProcessPool as exc:
        retire()
        raise HTTPException(503, "Restarting layout worker") from exc
    except (ValueError, TimeoutError) as exc:
        raise HTTPException(400, "Cannot process this PDF") from exc
    finally:
        app.state.busy = False
        if app.state.pool is not None:
            if app.state.timer:
                app.state.timer.cancel()
            app.state.timer = asyncio.get_running_loop().call_later(300, retire)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT, proxy_headers=False, access_log=False, workers=1)
