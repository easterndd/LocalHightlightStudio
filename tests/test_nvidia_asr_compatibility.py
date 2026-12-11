from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.providers import asr_worker, sensevoice


@pytest.mark.parametrize("error", ["CUBLAS_STATUS_NOT_SUPPORTED", "CUDA out of memory", "timeout"])
def test_gpu_precision_retry_and_job_cache(monkeypatch, tmp_path, error):
    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"x" * 100)
    monkeypatch.setattr(sensevoice, "_worker_environment", lambda: {})
    monkeypatch.setattr(sensevoice, "_windows_whisper_backends", lambda _: ("cuda",))
    calls = []

    def run(command, *, env, timeout, **kwargs):
        device = env.get("LHS_ASR_GPU_ATTEMPT") or env.get("LHS_ASR_DEVICE")
        precision = env.get("LHS_ASR_COMPUTE_TYPE", "")
        calls.append((device, precision))
        if device == "cuda" and precision == "int8_float16":
            if error == "timeout":
                import subprocess
                raise subprocess.TimeoutExpired(command, timeout)
            payload = {"schema_version": 1, "status": "retry", "error": error,
                       "diagnostics": {"gpu_name": "NVIDIA GeForce RTX 5060"}}
        else:
            payload = {"schema_version": 1, "status": "ok", "device": device,
                       "gpu_backend": "cuda" if device == "cuda" else "", "compute_type": precision,
                       "segments": [{"start": 0, "end": 1, "text": "real speech"}]}
        Path(command[-1]).write_text(json.dumps(payload), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sensevoice.subprocess, "run", run)
    token = sensevoice.asr_gpu_session.set({})
    try:
        for _ in range(2):
            assert sensevoice._transcribe_faster_whisper_sync(audio, 1)[0].text == "real speech"
        if error == "CUBLAS_STATUS_NOT_SUPPORTED":
            assert calls == [("cuda", "int8_float16"), ("cuda", "float16"), ("cuda", "float16")]
        else:
            assert calls == [("cuda", "int8_float16"), ("cpu", "")] * 2
    finally:
        sensevoice.asr_gpu_session.reset(token)
    calls.clear()
    sensevoice._transcribe_faster_whisper_sync(audio, 1)
    assert calls[0] == ("cuda", "int8_float16")


def test_explicit_gpu_precision_is_not_silently_replaced(monkeypatch):
    monkeypatch.setenv("LHS_ASR_GPU_ATTEMPT", "cuda")
    monkeypatch.setenv("LHS_ASR_COMPUTE_TYPE", "float16")
    engine = SimpleNamespace(get_supported_compute_types=lambda _: {"int8_float16"})
    with pytest.raises(RuntimeError, match="不支持指定计算类型 float16"):
        asr_worker._gpu_compute_type(engine)


def test_failed_gpu_payload_preserves_precision_and_diagnostics(monkeypatch, tmp_path):
    monkeypatch.setattr(asr_worker, "_cuda_compute", lambda: ("cuda", "int8_float16"))
    monkeypatch.setattr(asr_worker, "_transcribe_once", lambda *_: (_ for _ in ()).throw(
        RuntimeError("cuBLAS failed with status CUBLAS_STATUS_NOT_SUPPORTED")))
    monkeypatch.setattr(asr_worker, "cuda_diagnostics", lambda _: {"loaded_cuda_libraries": ["cuBLAS"]})
    payload = asr_worker._transcribe_gpu_only(tmp_path / "speech.wav", "cuda", None)
    assert payload["status"] == "retry"
    assert payload["compute_type"] == "int8_float16"
    assert payload["diagnostics"]["loaded_cuda_libraries"] == ["cuBLAS"]
