# -*- coding: utf-8 -*-
"""5.0.0-alpha.20 回归：本地受控模型目录、离线回退、VL 首选与健康冷却。

覆盖：
- 本地模型清单扫描 / SHA-256 校验（缺层、篡改识别）；
- Ollama 服务不可达时退回本地离线清单，空目录不崩溃；
- 候选顺序：视觉模型优先，纯文本兜底仅在已安装时进入，目录外未知模型不进入回退链；
- 模型健康连续失败冷却与成功复位不退化；
- 结构化回退链诊断不抛异常；
- 术语表替换回归。
"""
from __future__ import annotations

import hashlib
import json
import time

import pytest

import translation
import translation_policy
from translation_policy import (
    local_installed_set,
    scan_local_models,
    select_model_candidates,
    verify_local_models,
)


def _write_blob(root, digest, content: bytes) -> None:
    blobs = root / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    (blobs / f"sha256-{digest.split(':', 1)[1]}").write_bytes(content)


def _build_synthetic_model(root, tag="demo:3b", family="demo", ok=True) -> None:
    model_bytes = b"demo weights"
    model_digest = "sha256:" + hashlib.sha256(model_bytes).hexdigest()
    template_bytes = b"{{ .Prompt }}"
    template_digest = "sha256:" + hashlib.sha256(template_bytes).hexdigest()
    config_bytes = json.dumps({
        "model_family": family, "model_type": "3.8B", "file_type": "Q4_K_M",
    }).encode("utf-8")
    config_digest = "sha256:" + hashlib.sha256(config_bytes).hexdigest()
    _write_blob(root, model_digest, model_bytes)
    _write_blob(root, template_digest, template_bytes)
    _write_blob(root, config_digest, config_bytes)

    model_dir = root / "manifests" / "registry.ollama.ai" / "library" / "demo"
    model_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "config": {"digest": config_digest},
        "layers": [
            {"mediaType": "application/vnd.ollama.image.model",
             "digest": model_digest, "size": len(model_bytes)},
            {"mediaType": "application/vnd.ollama.image.template",
             "digest": template_digest, "size": len(template_bytes)},
        ],
    }
    (model_dir / tag.split(":", 1)[1]).write_text(
        json.dumps(manifest), encoding="utf-8")
    return model_digest, template_digest, config_digest


def test_local_inventory_scan_and_verify(monkeypatch, tmp_path):
    root = tmp_path / "ollama"
    _build_synthetic_model(root)
    monkeypatch.setenv("MANGJUAN_OLLAMA_MODELS", str(root))

    inventory = scan_local_models(root)
    assert "demo:3b" in inventory
    entry = inventory["demo:3b"]
    assert entry["family"] == "demo"
    assert entry["parameter_size"] == "3.8B"
    assert entry["quantization"] == "Q4_K_M"
    assert entry["capability"] == "text"  # 不在 VISION_MODEL_IDS 内
    assert entry["total_bytes"] > 0
    assert local_installed_set(root) == {"demo:3b"}

    verified = verify_local_models(root)
    assert verified["demo:3b"]["ok"] is True
    assert verified["demo:3b"]["missing"] == []
    assert verified["demo:3b"]["mismatch"] == []


def test_verify_detects_missing_and_tamper(monkeypatch, tmp_path):
    root = tmp_path / "ollama"
    model_digest, _template, _cfg = _build_synthetic_model(root)

    # 缺层：删掉 model blob。
    (root / "blobs" / f"sha256-{model_digest.split(':', 1)[1]}").unlink()
    missing = verify_local_models(root)["demo:3b"]
    assert missing["ok"] is False
    assert len(missing["missing"]) == 1

    # 篡改：重新写入后改 model blob 字节。
    model_digest, _t, _c = _build_synthetic_model(root)
    target = root / "blobs" / f"sha256-{model_digest.split(':', 1)[1]}"
    target.write_bytes(b"tampered")
    tampered = verify_local_models(root)["demo:3b"]
    assert tampered["ok"] is False
    assert len(tampered["mismatch"]) == 1


def test_local_fallback_when_service_down(monkeypatch, tmp_path):
    root = tmp_path / "ollama"
    _build_synthetic_model(root)
    monkeypatch.setenv("MANGJUAN_OLLAMA_MODELS", str(root))

    # 不可达端口：探测失败后应退回本地清单，不抛异常。
    installed, source, err = translation.detect_installed_models("http://127.0.0.1:1")
    assert installed == {"demo:3b"}
    assert source == "local"
    assert err

    # 空目录 + 服务不可达：返回空集合，来源 none。
    empty = tmp_path / "empty"
    monkeypatch.setenv("MANGJUAN_OLLAMA_MODELS", str(empty))
    installed2, source2, err2 = translation.detect_installed_models("http://127.0.0.1:1")
    assert installed2 == set()
    assert source2 == "none"
    assert err2


def test_vision_before_text_fallback_and_prefilter():
    installed = {"qwen2.5vl:3b", "qwen2.5:7b"}
    chain = select_model_candidates(installed, configured="")
    assert chain == ["qwen2.5vl:3b", "qwen2.5:7b"]

    # 仅文本兜底模型已安装：视觉候选缺失，文本兜底可进入链。
    chain_text = select_model_candidates({"qwen2.5:7b"}, configured="")
    assert chain_text == ["qwen2.5:7b"]

    # 仅视觉模型：不混入文本兜底。
    chain_v = select_model_candidates({"qwen2.5vl:3b"}, configured="")
    assert chain_v == ["qwen2.5vl:3b"]

    # 目录外未知模型：不进入自动回退链。
    assert select_model_candidates({"deepseek-r1:1.5b"}, configured="") == []


def test_catalog_carries_capability():
    models = translation_policy.candidate_models(
        {"qwen2.5vl:3b", "qwen2.5:7b"}, configured="")
    by_id = {m["id"]: m for m in models}
    assert by_id["qwen2.5vl:3b"]["capability"] == "vision"
    assert by_id["qwen2.5:7b"]["capability"] == "text"


def test_health_cooldown_filters_then_recovers():
    health = translation.MODEL_HEALTH
    model = "qwen2.5vl:3b"
    for _ in range(translation_policy.MODEL_FAILURE_COOLDOWN):
        health.record(model, False)
    snap = health.snapshot().get(model)
    assert snap["cooling"] is True
    assert model not in health.filter_healthy([model])

    # 成功复位后重新参与。
    health.record(model, True)
    snap2 = health.snapshot().get(model)
    assert snap2["cooling"] is False
    assert model in health.filter_healthy([model])


def test_model_chain_diagnistic_does_not_crash():
    chain = translation.ollama_model_chain()
    for key in ("host", "installed", "source", "candidates", "healthy",
                "health", "model_root", "local_inventory", "verified"):
        assert key in chain
    assert isinstance(chain["candidates"], list)
    assert isinstance(chain["healthy"], list)


def test_glossary_regression():
    from translation_glossary import apply, normalize
    glossary = normalize([{"term": "诺艾尔", "target": "诺艾尔", "aliases": ["诺埃尔"]}])
    lines = [{"jp": "ノエル", "zh": "他叫诺埃尔", "box": [1, 2, 3, 4]}]
    out = apply(lines, glossary, language="ja")
    assert out[0]["zh"] == "他叫诺艾尔"
    assert out[0]["box"] == [1, 2, 3, 4]
