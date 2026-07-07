from __future__ import annotations

import math
import os
import wave
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MODEL_CACHE_DIR = PROJECT_ROOT / ".codex_deps" / "huggingface"
DEFAULT_MODEL_ID = "MIT/ast-finetuned-audioset-10-10-0.4593"
DEFAULT_MODEL_NAME = "Audio Spectrogram Transformer (AudioSet)"
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_KEEP_THRESHOLD = 0.20
DEFAULT_REVIEW_THRESHOLD = 0.05
SNORE_LABELS = {"snoring"}

_MODEL_CACHE: dict[str, tuple[Any, Any, Any]] = {}


class ExternalModelUnavailable(RuntimeError):
    pass


def model_id() -> str:
    return os.environ.get("SNORE_EXTERNAL_MODEL_ID", DEFAULT_MODEL_ID).strip() or DEFAULT_MODEL_ID


def model_spec() -> dict[str, Any]:
    return {
        "name": DEFAULT_MODEL_NAME,
        "kind": "huggingface_audioset_audio_classifier",
        "model_id": model_id(),
        "provider": "Hugging Face",
        "source": "https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593",
        "target_labels": ["Snoring"],
        "note": "云端默认使用外部 AudioSet 预训练模型做鼾声初筛，不再使用本项目自训 H5 模型。",
    }


def thresholds() -> dict[str, float]:
    return {
        "keep": _env_float("SNORE_EXTERNAL_KEEP_THRESHOLD", DEFAULT_KEEP_THRESHOLD),
        "review": _env_float("SNORE_EXTERNAL_REVIEW_THRESHOLD", DEFAULT_REVIEW_THRESHOLD),
    }


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _read_wav_float(path: Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as wav_file:
        channels = wav_file.getnchannels()
        sample_width = wav_file.getsampwidth()
        sample_rate = wav_file.getframerate()
        frame_count = wav_file.getnframes()
        if sample_width != 2:
            raise ValueError(f"unsupported_sample_width_{sample_width}")
        raw = wav_file.readframes(frame_count)

    samples: list[float] = []
    frame_width = sample_width * channels
    for offset in range(0, len(raw), frame_width):
        channel_values = []
        for channel in range(channels):
            start = offset + channel * sample_width
            channel_values.append(int.from_bytes(raw[start : start + sample_width], "little", signed=True) / 32768.0)
        samples.append(sum(channel_values) / len(channel_values))
    return samples, sample_rate


def _resample_linear(samples: list[float], source_rate: int, target_rate: int) -> list[float]:
    if source_rate == target_rate or not samples:
        return samples

    target_count = max(1, int(round(len(samples) * target_rate / source_rate)))
    if target_count == 1:
        return [samples[0]]

    scale = (len(samples) - 1) / (target_count - 1)
    resampled: list[float] = []
    for index in range(target_count):
        position = index * scale
        left = int(math.floor(position))
        right = min(left + 1, len(samples) - 1)
        ratio = position - left
        resampled.append(samples[left] * (1.0 - ratio) + samples[right] * ratio)
    return resampled


def _load_model(current_model_id: str) -> tuple[Any, Any, Any]:
    if current_model_id in _MODEL_CACHE:
        return _MODEL_CACHE[current_model_id]

    MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(MODEL_CACHE_DIR))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(MODEL_CACHE_DIR / "transformers"))
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    try:
        import torch
        from transformers import AutoFeatureExtractor, AutoModelForAudioClassification
    except ImportError as exc:
        raise ExternalModelUnavailable(
            "缺少外部模型依赖：需要安装 torch、transformers、numpy 后才能运行 AST AudioSet 模型"
        ) from exc

    try:
        extractor = AutoFeatureExtractor.from_pretrained(current_model_id, local_files_only=True)
        model = AutoModelForAudioClassification.from_pretrained(current_model_id, local_files_only=True)
        model.eval()
    except Exception as exc:
        raise ExternalModelUnavailable(f"外部模型加载失败：{exc}") from exc

    _MODEL_CACHE[current_model_id] = (torch, extractor, model)
    return _MODEL_CACHE[current_model_id]


def classify_audio_file(path: Path) -> dict[str, Any]:
    current_model_id = model_id()
    torch, extractor, model = _load_model(current_model_id)
    samples, sample_rate = _read_wav_float(path)
    target_rate = int(getattr(extractor, "sampling_rate", None) or DEFAULT_SAMPLE_RATE)
    samples = _resample_linear(samples, sample_rate, target_rate)

    try:
        inputs = extractor(samples, sampling_rate=target_rate, return_tensors="pt")
        with torch.no_grad():
            logits = model(**inputs).logits[0]
            scores = torch.sigmoid(logits)
    except Exception as exc:
        raise ExternalModelUnavailable(f"外部模型推理失败：{exc}") from exc

    id_to_label = getattr(model.config, "id2label", {}) or {}
    top_k = min(10, int(scores.shape[-1]))
    top_values, top_indices = torch.topk(scores, k=top_k)
    top_labels = []
    for value, label_index in zip(top_values.tolist(), top_indices.tolist()):
        top_labels.append(
            {
                "label": str(id_to_label.get(int(label_index), label_index)),
                "score": round(float(value), 6),
            }
        )

    snore_score = 0.0
    snore_label = "Snoring"
    for index, value in enumerate(scores.tolist()):
        label = str(id_to_label.get(index, index))
        if label.strip().lower() in SNORE_LABELS:
            score = float(value)
            if score > snore_score:
                snore_score = score
                snore_label = label

    current_thresholds = thresholds()
    if snore_score >= current_thresholds["keep"]:
        label = "snore_like"
        reason = f"外部 AudioSet 模型识别到 {snore_label}"
    elif snore_score >= current_thresholds["review"]:
        label = "uncertain"
        reason = f"外部 AudioSet 模型给出较弱的 {snore_label} 候选"
    else:
        label = "non_snore_like"
        reason = "外部 AudioSet 模型未给出明显鼾声证据"

    return {
        "status": "ready",
        "model_name": DEFAULT_MODEL_NAME,
        "model_id": current_model_id,
        "model_backend": "huggingface_ast_audioset",
        "model_ready": True,
        "label": label,
        "snore_score": round(snore_score, 6),
        "target_label": snore_label,
        "top_labels": top_labels,
        "thresholds": current_thresholds,
        "reason": reason,
    }
