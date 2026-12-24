"""Document tasks (ADR-0015): fetches the file, has it read in a process of its own, and keeps pictures of
its pages as evidence."""

import base64
import hashlib
import json
import logging
import subprocess
import sys
import time
from typing import Any

from studio_worker.control_plane import ApiError
from studio_worker.results import Context, Evidence, Result

if sys.platform == "win32":
    import pywintypes
    import win32job

log = logging.getLogger("studio-worker")
MEMORY = 1536 * 1024 * 1024


def run(payload: dict[str, Any], context: Context) -> Result:
    begin = time.monotonic()
    try:
        content = context.document()
    except ApiError as e:
        return Result(error_code="DocumentUnavailable", error_message="The control plane did not provide the document: "
                      + str(e)[:300])
    if hashlib.sha256(content).hexdigest() != payload["sha256"]:
        return Result(error_code="DocumentUnavailable", error_message="The document changed on its way to the worker.")
    if context.cancelled():
        return Result(error_code="Cancelled", error_message="The task was cancelled.")
    header = {name: payload[name] for name in ("mediaType", "types", "decided")}
    answer = _read(json.dumps(header).encode() + b"\n" + content, float(payload.get("timeoutSeconds") or 120), context)
    if error := answer.get("error"):
        return Result(error_code=error["code"], error_message=error["message"])
    images = [Evidence("SCREENSHOT", f"page-{i}", base64.b64decode(image))
              for i, image in enumerate(answer.pop("images"), 1)]
    found = sum(f["value"] is not None for f in answer["fields"].values())
    scanned = sum(p["scanned"] for p in answer["pages"])
    return Result(answer, evidence=images, log=[
        f"{len(content)} bytes, SHA-256 {payload['sha256']}",
        f"{len(images)} page(s), {scanned} of them read by text recognition",
        f"Kind: {answer['type'] or 'not recognized'} {answer['scores'] or ''}".rstrip(),
        f"{found} of {len(answer['fields'])} values found by rules, "
        f"{sum(len(t['rows']) for t in answer['tables'].values())} table rows, {time.monotonic() - begin:.1f} s"])


def _read(request: bytes, seconds: float, context: Context) -> dict[str, Any]:
    process = subprocess.Popen([sys.executable, "-I", "-m", "studio_worker.document_reader"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    limit = _limited(process)
    deadline, given = time.monotonic() + seconds, request
    try:
        while True:
            try:
                out, problems = process.communicate(given, timeout=max(0.0, min(0.5, deadline - time.monotonic())))
                break
            except subprocess.TimeoutExpired:
                given = b""  # what was given already is not lost
                if context.cancelled():
                    return _error("Cancelled", "The task was cancelled.")
                if time.monotonic() > deadline:
                    return _error("OperationTimeout", f"Reading the document took longer than {seconds:g} s.")
        if process.returncode:
            log.warning("The document reader ended with %d: %s", process.returncode, problems.decode()[-2000:])
            return _error("DocumentUnreadable", "The document could not be read: the reader ended unexpectedly.")
        answer: dict[str, Any] = json.loads(out)
        return answer
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        del limit  # closing the job ends whatever is left


def _error(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _limited(process: subprocess.Popen[bytes]) -> Any:
    """Windows ends the reader when it takes too much memory, or when the worker itself ends."""
    if sys.platform != "win32":
        return None
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                                                     | win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY)
    limits["ProcessMemoryLimit"] = MEMORY
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    try:
        win32job.AssignProcessToJobObject(job, int(process._handle))  # type: ignore[attr-defined]
    except pywintypes.error:
        log.warning("The document reader could not be limited")
    return job
