#!/usr/bin/env python3
"""Install or verify the separate Apple Silicon PP-StructureV3 worker."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

BASE = Path.home() / "Library/Application Support/StockViewAgent/PaddleOCR"
LABEL = "com.stockviewagent.paddleocr"
PLIST = Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
SOURCE = Path(__file__).with_name("paddle_layout_service.py")
SCRIPT = BASE / SOURCE.name
PYTHON = BASE / "env/bin/python"
MODELS = BASE / "cache/official_models"
BOS = "https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/"
CONVERT = {"PP-DocLayout-M", "PP-OCRv5_mobile_det", "PP-OCRv5_mobile_rec"}
SHA256 = {
    "PP-DocLayout-M": "f61a1839dac9dfd44fe427df84edd5635f4661e84fae9c2c34cdf9c65e5b7b5e",
    "PP-OCRv5_mobile_det": "50446e5d01ac2a73d5319c89513281f6578414c888c602f9af13f93feefffc58",
    "PP-OCRv5_mobile_rec": "566b9512b34e34a9f0db54d87b51fa5a0b9ed2cf1ab7e49728cc0b8b5a64f414",
    "PP-LCNet_x1_0_doc_ori": "282337df5c41f7cdf8dacd5acf71fddfdc10218399f4b318463c17f4eae96c97",
    "PP-LCNet_x1_0_table_cls": "d00942b82838dd00b8a04f4db4f5cc0c146d27f4a56eb2fd3986de86e3e844bf",
    "SLANet_plus": "68526c5c6573a8a17cdc14805e026f11c2545e42d89a1317bb58d3e1e4b58318",
    "RT-DETR-L_wired_table_cell_det": "da4a5ec40f1d86fd00aa6dc739e8e9d18a575b9960c0798be3ec93c47025074d",
    "RT-DETR-L_wireless_table_cell_det": "6f0a78b0444fb0e50f7762a78c15ca38df6402b814558ef00dbcb1f5fc2a5a3d",
}


def launch_config():
    return {
        "Label": LABEL,
        "ProgramArguments": [str(PYTHON), "-I", str(SCRIPT)],
        "WorkingDirectory": str(BASE),
        "EnvironmentVariables": {
            "HOME": str(Path.home()), "PADDLE_PDX_CACHE_HOME": str(BASE / "cache"),
            "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True", "PYTHONUNBUFFERED": "1",
            "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "3",
        },
        "RunAtLoad": True,
        # This agent only runs inference while a user request is waiting.
        # Standard launchd throttling can starve the synchronous OCR request.
        "ProcessType": "Interactive",
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 15,
        "StandardErrorPath": str(BASE / "paddle.log"),
        "StandardOutPath": str(BASE / "paddle.log"),
    }


def install():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use Python 3.12 to install the pinned macOS runtime")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    if not PYTHON.exists():
        subprocess.run([sys.executable, "-m", "venv", BASE / "env"], check=True)
    subprocess.run([PYTHON, "-I", "-m", "pip", "install", "paddlepaddle==3.3.1", "paddlex==3.8.0",
                    "paddleocr[doc-parser]==3.8.0", "onnxruntime==1.32.0", "paddle2onnx==2.1.0",
                    "onnx==1.17.0", "fastapi==0.170.1", "uvicorn==0.58.0", "pypdfium2==5.16.1"], check=True)
    for name, expected in SHA256.items():
        target = MODELS / name
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=MODELS) as work:
                archive = Path(work) / "model.tar"
                subprocess.run(["curl", "--proto", "=https", "-fsSL", "--retry", "2", "--max-time", "900",
                                f"{BOS}{name}_infer.tar", "-o", archive], check=True)
                with archive.open("rb") as fp:
                    if hashlib.file_digest(fp, "sha256").hexdigest() != expected:
                        raise SystemExit(f"Upstream model hash changed: {name}")
                with tarfile.open(archive) as bundle:
                    bundle.extractall(work, filter="data")
                config, = Path(work).rglob("inference.yml")
                config.parent.rename(target)
        if name in CONVERT and not (target / "inference.onnx").exists():
            with tempfile.TemporaryDirectory(dir=MODELS) as work:
                output = Path(work) / "inference.onnx"
                subprocess.run([PYTHON.with_name("paddle2onnx"), "--model_dir", target,
                                "--model_filename", "inference.json", "--params_filename", "inference.pdiparams",
                                "--save_file", output, "--opset_version", "17", "--optimize_tool", "None"], check=True)
                output.rename(target / output.name)


def check_files():
    if not PYTHON.is_file():
        raise SystemExit(f"Missing dedicated runtime at {PYTHON}")
    for name in SHA256:
        for suffix in ["yml", "pdiparams", "onnx" if name in CONVERT else "json"]:
            path = MODELS / name / f"inference.{suffix}"
            if not path.is_file() or not path.stat().st_size:
                raise SystemExit(f"Missing model asset at {path}")


def health():
    client = http.client.HTTPConnection("127.0.0.1", 17861, timeout=5)
    try:
        client.request("GET", "/health")
        response = client.getresponse()
        if response.status != 200:
            raise SystemExit("Unexpected service on port 17861")
        return json.loads(response.read(2048))
    finally:
        client.close()


def register():
    config = launch_config()
    domain = f"gui/{os.getuid()}"
    if PLIST.exists():
        if plistlib.loads(PLIST.read_bytes()).get("ProgramArguments") != config["ProgramArguments"]:
            raise SystemExit(f"Refusing to replace another agent at {PLIST}")
        loaded = subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL).returncode == 0
        if loaded:
            if health()["busy"]:
                raise SystemExit("A report is being parsed. Retry after it finishes.")
            subprocess.run(["launchctl", "bootout", domain, PLIST], check=True)
    else:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 17861))
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SOURCE, SCRIPT)
    PLIST.write_bytes(plistlib.dumps(config))
    PLIST.chmod(0o600)
    subprocess.run(["launchctl", "bootstrap", domain, PLIST], check=True)
    for _ in range(60):
        try:
            if health()["ready"]:
                return
        except OSError:
            time.sleep(1)
    raise SystemExit(f"Worker did not start. Check {BASE / 'paddle.log'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "register", "check"])
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("This setup targets macOS on Apple Silicon")
    if args.action == "install":
        install()
    check_files()
    if args.action != "check":
        register()
    if (not PLIST.exists() or plistlib.loads(PLIST.read_bytes()) != launch_config()
            or not SCRIPT.exists() or SCRIPT.read_bytes() != SOURCE.read_bytes()):
        raise SystemExit("Launch agent missing or out of date. Run register.")
    print(health())


if __name__ == "__main__":
    main()
