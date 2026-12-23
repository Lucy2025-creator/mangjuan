# -*- coding: utf-8 -*-
"""个人账号与多端同步。

支持的同步身份：
- GitHub：OAuth Device Flow 登录，数据写入私有 Gist；
- GitLab：Personal Access Token 登录，数据写入私有 Snippet；
- WebDAV：坚果云 / Nextcloud / 群晖等，账号密码写入任意 WebDAV 目录。

设计约束：
- 凭据只落在本机 account.json，不进同步包，不返回给前端；
- 同步包只包含阅读进度、收藏、历史、统计和白名单设置；
- 拉取采用合并，不直接覆盖本机；上传和拉取都返回可核对的数量。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import requests

import network
import settings as prefs
import userdata

ROOT = Path(os.environ.get("MJ_ROOT") or Path(__file__).resolve().parent)
FILE = ROOT / "account.json"
LOCK = threading.Lock()
DEVICE_FLOWS = {}
GITHUB_CLIENT_ID = os.environ.get("MJ_GITHUB_CLIENT_ID", "178c6fc778ccc68e1d6a")
GITHUB_SCOPES = "gist read:user"
GIST_FILE = "mangjuan-sync.json"
GIST_DESC = "漫卷个人数据同步 · 请勿删除"
WEBDAV_FILE = "mangjuan-sync.json"
UA = "Mangjuan/3.8 personal sync"


BACKUP_DIR = ROOT / "sync-backups"
SYNC_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def _blank():
    return {
        "provider": "", "login": "", "avatar": "", "token": "", "webdav_url": "",
        "webdav_user": "", "webdav_password": "", "github_gist_id": "",
        "gitlab_snippet_id": "", "last_sync": 0, "last_direction": "",
        "last_error": "", "auto": False,
        "last_conflict_policy": "last_write_wins",
        "sync_key": "", "device_id": "", "peers": [], "last_backup": 0,
        "pending_conflicts": None,
    }


def _load():
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        base = _blank()
        if isinstance(data, dict):
            base.update({key: data[key] for key in base if key in data})
        if not isinstance(base.get("peers"), list):
            base["peers"] = []
        return base
    except (OSError, ValueError):
        return _blank()


def _ensure_keys(data=None):
    """3.12.0：每台设备一个 device_id 和 256 位同步密钥；密钥只存本机，不进同步包。"""
    data = data if data is not None else _load()
    changed = False
    if not data.get("device_id"):
        data["device_id"] = secrets.token_hex(8)
        changed = True
    if not SYNC_KEY_RE.match(str(data.get("sync_key") or "")):
        data["sync_key"] = secrets.token_hex(32)
        changed = True
    if changed:
        _save(data)
    return data


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(FILE)


def _http(method, url, *, headers=None, params=None, json_body=None, data=None, timeout=(6, 18)):
    """GitHub / GitLab / WebDAV 共用出口；代理优先，失败再直连，TLS 仅在校验失败时降级。"""
    request_headers = {"User-Agent": UA}
    if headers:
        request_headers.update(headers)
    proxies = network.proxies()
    last = None
    for verify in (True, False):
        try:
            with requests.request(method, url, headers=request_headers, params=params,
                                  json=json_body, data=data, timeout=timeout,
                                  proxies=proxies, verify=verify, stream=True) as response:
                if response.status_code >= 400:
                    try:
                        detail = response.raw.read(4000, decode_content=True).decode("utf-8", "ignore")
                    except Exception:  # noqa: BLE001
                        detail = ""
                    raise RuntimeError(network.redact(f"HTTP {response.status_code}: {detail[:220]}"))
                body = response.raw.read(8_000_000, decode_content=True)
                response._content = body
                return response
        except requests.exceptions.SSLError as exc:
            last = exc
            continue
        except requests.exceptions.RequestException as exc:
            last = exc
            break
    raise RuntimeError(network.redact(f"网络请求失败: {type(last).__name__}: {last}"))


def _json(response):
    try:
        return json.loads(response.content.decode("utf-8", "ignore"))
    except ValueError as exc:
        raise RuntimeError("服务端没有返回 JSON") from exc


def _github_user(token):
    response = _http("GET", "https://api.github.com/user",
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    data = _json(response)
    return {"login": data.get("login", ""), "avatar": data.get("avatar_url", ""), "id": data.get("id")}


def _store_token(token, provider, profile):
    token = str(token or "").strip()
    if not token:
        raise RuntimeError("Token 为空")
    data = _load()
    data.update({"provider": provider, "token": token, "login": profile.get("login", ""),
                 "avatar": profile.get("avatar", ""), "last_error": ""})
    _save(data)
    return status()


def status():
    data = _ensure_keys(_load())
    key = data.get("sync_key") or ""
    pending = data.get("pending_conflicts")
    return {"ok": True,
        "logged_in": bool(data.get("token") or (data.get("provider") == "webdav" and data.get("webdav_url"))),
        "provider": data.get("provider") or "",
        "login": data.get("login") or "",
        "avatar": data.get("avatar") or "",
        "webdav_url": data.get("webdav_url") or "",
        "webdav_user": data.get("webdav_user") or "",
        "gist_id": data.get("github_gist_id") or "",
        "snippet_id": data.get("gitlab_snippet_id") or "",
        "last_sync": data.get("last_sync") or 0,
        "last_direction": data.get("last_direction") or "",
        "last_error": data.get("last_error") or "",
        "auto": bool(data.get("auto")),
        "last_conflict_policy": data.get("last_conflict_policy") or "last_write_wins",
        "device_id": data.get("device_id") or "",
        "fingerprint": hashlib.sha256(key.encode()).hexdigest()[:12] if key else "",
        "encrypted": bool(key),
        "peers": [{"url": peer.get("url"), "device_id": peer.get("device_id"),
                   "fingerprint": peer.get("fingerprint"), "added": peer.get("added")}
                  for peer in data.get("peers") or [] if isinstance(peer, dict)],
        "last_backup": data.get("last_backup") or 0,
        "has_pending_conflicts": bool(pending),
        "pending_conflicts": (pending.get("conflicts") if isinstance(pending, dict) else []) or [],
    }


def login_github_token(token):
    profile = _github_user(token)
    if not profile.get("login"):
        raise RuntimeError("GitHub 没有返回登录名")
    return _store_token(token, "github", profile)


def login_gitlab_token(token):
    response = _http("GET", "https://gitlab.com/api/v4/user",
                     headers={"PRIVATE-TOKEN": token})
    profile = _json(response)
    return _store_token(token, "gitlab", {"login": profile.get("username", ""),
                                          "avatar": profile.get("avatar_url", "")})


def device_start():
    flow_id = secrets.token_urlsafe(18)
    response = _http("POST", "https://github.com/login/device/code",
                     headers={"Accept": "application/json"},
                     data={"client_id": GITHUB_CLIENT_ID, "scope": GITHUB_SCOPES})
    data = _json(response)
    if not data.get("device_code"):
        raise RuntimeError(data.get("error_description") or "GitHub 没有返回设备码")
    DEVICE_FLOWS[flow_id] = {
        "device_code": data["device_code"],
        "created": time.time(),
        "expires_in": int(data.get("expires_in") or 900),
        "interval": max(5, int(data.get("interval") or 5)),
    }
    return {"flow_id": flow_id, "user_code": data.get("user_code", ""),
            "verification_uri": data.get("verification_uri", "https://github.com/login/device"),
            "expires_in": int(data.get("expires_in") or 900),
            "interval": max(5, int(data.get("interval") or 5))}


def device_poll(flow_id):
    flow = DEVICE_FLOWS.get(flow_id)
    if not flow:
        return {"state": "expired", "message": "登录会话已过期，请重新获取设备码"}
    if time.time() - flow["created"] > flow["expires_in"]:
        DEVICE_FLOWS.pop(flow_id, None)
        return {"state": "expired", "message": "设备码已过期"}
    response = _http("POST", "https://github.com/login/oauth/access_token",
                     headers={"Accept": "application/json"},
                     data={"client_id": GITHUB_CLIENT_ID,
                           "device_code": flow["device_code"],
                           "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    data = _json(response)
    if data.get("error") in {"authorization_pending", "slow_down"}:
        return {"state": "pending", "message": "等待你在 GitHub 页面确认授权"}
    if data.get("error"):
        DEVICE_FLOWS.pop(flow_id, None)
        return {"state": "error", "message": data.get("error_description") or data["error"]}
    token = data.get("access_token")
    if not token:
        return {"state": "pending", "message": "GitHub 还没有返回访问令牌"}
    DEVICE_FLOWS.pop(flow_id, None)
    try:
        return {"state": "ok", "account": login_github_token(token)}
    except Exception as exc:  # noqa: BLE001
        return {"state": "error", "message": str(exc)}


def configure_webdav(url, username, password):
    value = (url or "").strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise RuntimeError("WebDAV 地址必须以 http:// 或 https:// 开头")
    if not username:
        raise RuntimeError("WebDAV 用户名不能为空")
    data = _load()
    data.update({"provider": "webdav", "webdav_url": value, "webdav_user": username,
                 "webdav_password": password or "", "last_error": ""})
    _save(data)
    return status()


def logout():
    data = _load()
    data.update({"provider": "", "login": "", "avatar": "", "token": "",
                 "webdav_url": "", "webdav_user": "", "webdav_password": "",
                 "github_gist_id": "", "gitlab_snippet_id": "", "last_sync": 0,
                 "last_direction": "", "last_error": ""})
    _save(data)
    return {"ok": True}


# ---- 3.12.0：加密、备份、合并冲突 ----

def _qr_svg(text):
    try:
        import qrcodegen  # noqa: PLC0415
        qr = qrcodegen.QrCode.encode_text(text, qrcodegen.QrCode.Ecc.MEDIUM)
        size = qr.get_size()
        border = 4
        parts = []
        for y in range(size):
            for x in range(size):
                if qr.get_module(x, y):
                    parts.append(f"M{x + border},{y + border}h1v1h-1z")
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size + border * 2} {size + border * 2}" '
                f'shape-rendering="crispEdges" role="img" aria-label="局域网配对二维码">'
                f'<rect width="100%" height="100%" fill="#ffffff"/>'
                f'<path d="{"".join(parts)}" fill="#000000"/></svg>')
    except Exception:  # noqa: BLE001
        return ""


def _pair_code(sync_key):
    return base64.b32encode(bytes.fromhex(sync_key)).decode("ascii").rstrip("=")


def _key_from_code(code):
    raw = re.sub(r"[\s-]+", "", str(code or "")).upper()
    if not raw:
        raise ValueError("配对码为空")
    if SYNC_KEY_RE.match(raw.lower()):
        return raw.lower()
    pad = "=" * ((8 - len(raw) % 8) % 8)
    try:
        decoded = base64.b32decode(raw + pad)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("配对码格式不正确") from exc
    if len(decoded) != 32:
        raise ValueError("配对码长度不正确")
    return decoded.hex()


def _fingerprint(sync_key):
    return hashlib.sha256(sync_key.encode()).hexdigest()[:12]


def _derive_keys(sync_key, salt):
    raw = bytes.fromhex(sync_key) if SYNC_KEY_RE.match(str(sync_key)) else hashlib.sha256(str(sync_key).encode()).digest()
    return hashlib.pbkdf2_hmac("sha256", raw, salt, 120000, dklen=64)


def _stream_xor(data, key, nonce):
    stream = bytearray()
    counter = 0
    while len(stream) < len(data):
        stream.extend(hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(a ^ b for a, b in zip(data, stream[:len(data)]))


def encrypt_bundle(bundle, sync_key):
    """HMAC-SHA256 流加密 + Encrypt-then-MAC；云端与局域网只见到密文。"""
    if not SYNC_KEY_RE.match(str(sync_key or "")):
        raise RuntimeError("同步密钥无效")
    plain = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = secrets.token_bytes(16)
    salt = secrets.token_bytes(16)
    keys = _derive_keys(sync_key, salt)
    enc_key, mac_key = keys[:32], keys[32:]
    cipher = _stream_xor(plain, enc_key, nonce)
    tag = hmac.new(mac_key, b"mangjuan-sync-v2" + salt + nonce + cipher, hashlib.sha256).digest()
    return {"app": "mangjuan-encrypted", "version": 2,
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "salt": base64.b64encode(salt).decode("ascii"),
            "ciphertext": base64.b64encode(cipher).decode("ascii"),
            "tag": base64.b64encode(tag).decode("ascii")}


def decrypt_bundle(payload, sync_key):
    if not isinstance(payload, dict):
        raise RuntimeError("云端文件格式不正确")
    if payload.get("app") == "mangjuan":
        return payload  # 旧版明文包，读取后下次上传自动升级为密文
    if payload.get("app") != "mangjuan-encrypted":
        raise RuntimeError("云端文件不是漫卷同步包")
    if not SYNC_KEY_RE.match(str(sync_key or "")):
        raise RuntimeError("本机缺少同步密钥，请先用配对码接入")
    try:
        nonce = base64.b64decode(payload["nonce"])
        salt = base64.b64decode(payload["salt"])
        cipher = base64.b64decode(payload["ciphertext"])
        tag = base64.b64decode(payload["tag"])
    except (KeyError, ValueError) as exc:
        raise RuntimeError("云端密文包损坏") from exc
    keys = _derive_keys(sync_key, salt)
    enc_key, mac_key = keys[:32], keys[32:]
    expected = hmac.new(mac_key, b"mangjuan-sync-v2" + salt + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise RuntimeError("同步密钥不匹配：请用“配对码”接入同一同步密钥，本机数据未被修改")
    try:
        plain = _stream_xor(cipher, enc_key, nonce)
        bundle = json.loads(plain.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError("云端同步包解密失败") from exc
    if not isinstance(bundle, dict) or bundle.get("app") not in {"mangjuan", "mangjuan-backup"}:
        raise RuntimeError("解密后的文件不是漫卷同步包")
    return bundle


def set_sync_key(code):
    """用配对码设置本机同步密钥；返回指纹，不返回密钥本身。"""
    key = _key_from_code(code)
    data = _ensure_keys(_load())
    data["sync_key"] = key
    _save(data)
    return {"ok": True, "fingerprint": _fingerprint(key), "device_id": data.get("device_id")}


def _bundle(data=None):
    data = data or _ensure_keys(_load())
    try:
        import reader2  # noqa: PLC0415
        notes = reader2.export_notes()
    except Exception:  # noqa: BLE001
        notes = {}
    try:
        import storage  # noqa: PLC0415
        sources = storage._read_sources()
    except Exception:  # noqa: BLE001
        sources = []
    return {
        "app": "mangjuan",
        "version": 2,
        "device": data.get("device_id") or "",
        "exported": int(time.time()),
        "userdata": userdata.export_data(),
        "settings": prefs.export_safe(),
        "reader_notes": notes,
        "sources": sources,
    }


def _summary(bundle):
    data = bundle.get("userdata") if isinstance(bundle.get("userdata"), dict) else {}
    notes = bundle.get("reader_notes") if isinstance(bundle.get("reader_notes"), dict) else {}
    return {"progress": len(data.get("progress") or {}),
            "favorites": len(data.get("favorites") or []),
            "history": len(data.get("history") or []),
            "bookmarks": len(data.get("bookmarks") or []),
            "notes": sum(len(rows) for rows in notes.values() if isinstance(rows, list)),
            "achievements": len((data.get("achievements") or {}).get("unlocked") or {}),
            "sources": len(bundle.get("sources") or [])}


def _backup(reason="sync"):
    """同步前自动备份本机数据（加密写入 sync-backups/，保留最近 12 份）。"""
    data = _ensure_keys(_load())
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"app": "mangjuan-backup", "created": time.time(), "reason": reason, "bundle": _bundle(data)}
    envelope = encrypt_bundle(payload, data["sync_key"])
    name = f"sync-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}-{reason}.json"
    target = BACKUP_DIR / name
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    try:
        files = sorted(BACKUP_DIR.glob("sync-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[12:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass
    data = _load()
    data["last_backup"] = int(time.time())
    _save(data)
    return name


def restore_backup(name=None):
    data = _ensure_keys(_load())
    files = sorted(BACKUP_DIR.glob("sync-*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if BACKUP_DIR.is_dir() else []
    if not files:
        raise RuntimeError("没有可恢复的同步备份")
    target = next((p for p in files if p.name == name), files[0]) if name else files[0]
    envelope = json.loads(target.read_text(encoding="utf-8"))
    payload = decrypt_bundle(envelope, data["sync_key"])
    bundle = payload.get("bundle") if isinstance(payload, dict) else None
    if not isinstance(bundle, dict):
        raise RuntimeError("备份文件损坏")
    return _apply_remote(bundle, choices=None, backup_name=None, direction="restore", url="", provider="backup")


def merge_notes(local_notes, remote_notes, choices=None):
    choices = choices if isinstance(choices, dict) else {}
    conflicts = []
    merged = {}
    chapters = set((local_notes or {})) | set((remote_notes or {}))
    for chapter in chapters:
        lrows = local_notes.get(chapter) if isinstance(local_notes, dict) else []
        rrows = remote_notes.get(chapter) if isinstance(remote_notes, dict) else []
        lrows = [r for r in (lrows or []) if isinstance(r, dict) and r.get("id")]
        rrows = [r for r in (rrows or []) if isinstance(r, dict) and r.get("id")]
        by_id = {str(r["id"]): dict(r) for r in lrows}
        order = [str(r["id"]) for r in lrows]
        for rr in rrows:
            rid = str(rr["id"])
            if rid not in by_id:
                by_id[rid] = dict(rr)
                order.append(rid)
                continue
            lr = by_id[rid]
            differs = any(str(lr.get(k, "")) != str(rr.get(k, ""))
                          for k in ("type", "page", "paragraph", "text", "note", "color"))
            if differs:
                cid = f"note:{chapter}:{rid}"
                lts = float(lr.get("updated_at") or lr.get("created_at") or 0)
                rts = float(rr.get("updated_at") or rr.get("created_at") or 0)
                default = "remote" if rts > lts else "local"
                winner = choices.get(cid) or default
                conflicts.append({"id": cid, "kind": "note", "label": f"批注 · {(lr.get('text') or lr.get('note') or rid)[:60]}",
                                  "local": lr, "remote": rr, "local_ts": lts, "remote_ts": rts,
                                  "default": default})
                if winner == "remote":
                    by_id[rid] = dict(rr)
        if by_id:
            merged[chapter] = [by_id[i] for i in order if i in by_id]
    return merged, conflicts


def _clear_pending():
    data = _load()
    if data.get("pending_conflicts"):
        data["pending_conflicts"] = None
        _save(data)


def resolve_conflicts(choices=None):
    """3.12.0：按用户选择裁决冲突。先恢复同步前本机快照，再把远端包按选择合并，避免默认值覆盖后无法改选。"""
    data = _ensure_keys(_load())
    pending = data.get("pending_conflicts")
    if not isinstance(pending, dict) or not pending.get("remote"):
        raise RuntimeError("没有待处理的同步冲突")
    choices = choices if isinstance(choices, dict) else {}
    remote_bundle = decrypt_bundle(pending["remote"], data["sync_key"])
    base_name = str(pending.get("base") or "")
    base_path = BACKUP_DIR / base_name if base_name else None
    if base_path and base_path.is_file():
        try:
            payload = decrypt_bundle(json.loads(base_path.read_text(encoding="utf-8")), data["sync_key"])
            base_bundle = payload.get("bundle") if isinstance(payload, dict) else None
            if isinstance(base_bundle, dict):
                userdata.import_data(base_bundle, merge=False)
                try:
                    import reader2  # noqa: PLC0415
                    reader2.replace_notes(base_bundle.get("reader_notes") or {})
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
    backup_name = _backup("before-resolve")
    result = _apply_remote(remote_bundle, choices=choices, backup_name=backup_name,
                           direction=str(pending.get("direction") or "pull"),
                           url=str(pending.get("url") or ""), provider=str(pending.get("provider") or ""))
    remaining = [c for c in result.get("conflicts") or [] if c.get("id") not in choices]
    if not remaining:
        _clear_pending()
    else:
        latest = _load()
        if isinstance(latest.get("pending_conflicts"), dict):
            latest["pending_conflicts"]["conflicts"] = [
                {"id": c.get("id"), "kind": c.get("kind"), "label": c.get("label"),
                 "local_ts": c.get("local_ts", 0), "remote_ts": c.get("remote_ts", 0)} for c in remaining]
            _save(latest)
    result["conflicts"] = remaining
    result["conflict_count"] = len(remaining)
    return result


def _apply_remote(bundle, choices=None, backup_name=None, direction="pull", url="", provider="", record=True,
                  conflict_policy="last_write_wins", apply_sources=False):
    """把远端（或备份）合并到本机：先自动备份，冲突允许手动裁决，零数据丢失。

    alpha.7：
    - ``apply_sources`` 默认 False：同步包携带的来源偏好不覆盖本机偏好，只有显式
      传 True（或旧调用方在配置里开启）时才写入本机来源偏好；
    - 返回 ``applied / skipped / conflict`` 三类计数明细：``conflict`` 为检出冲突总数，
      ``skipped`` 为仍待手动裁决的冲突数，``applied`` 为本轮实际采纳的远端记录数；
    - 旧端不带新字段时行为与 alpha.6 一致（个人数据合并、设置白名单导入照常）。
    """
    if not isinstance(bundle, dict) or not isinstance(bundle.get("userdata"), dict):
        return {"ok": False, "error": "同步包缺少个人数据", "conflicts": [],
                "direction": direction, "provider": provider}
    conflict_policy = str(conflict_policy or "last_write_wins").strip().lower()
    if conflict_policy not in {"last_write_wins", "prefer_local", "prefer_remote"}:
        conflict_policy = "last_write_wins"
    choices = choices if isinstance(choices, dict) else {}
    data = _ensure_keys(_load())
    if backup_name is None:
        backup_name = _backup(f"before-{direction}")
    user_result = userdata.import_data(bundle, merge=True, choices=choices, policy=conflict_policy)
    try:
        import reader2  # noqa: PLC0415
        local_notes = reader2.export_notes()
        merged_notes, note_conflicts = merge_notes(local_notes, bundle.get("reader_notes") or {}, choices)
        reader2.import_notes(merged_notes, choices=choices)
    except Exception:  # noqa: BLE001
        note_conflicts = []
    prefs.import_safe(bundle.get("settings") or {})
    sources_applied = bool(apply_sources)
    if sources_applied:
        try:
            import storage  # noqa: PLC0415
            storage._apply_sources(bundle.get("sources"))
        except Exception:  # noqa: BLE001
            pass
    conflicts = list(user_result.get("conflicts") or []) + list(note_conflicts or [])
    conflict_count = len(conflicts)
    pending = [c for c in conflicts if c.get("id") not in choices]
    resolved = conflict_count - len(pending)
    summary = _summary(bundle)
    remote_rows = (summary.get("progress", 0) + summary.get("favorites", 0)
                   + summary.get("history", 0) + summary.get("bookmarks", 0)
                   + summary.get("notes", 0))
    applied = max(0, remote_rows - conflict_count) + resolved
    skipped = len(pending)
    if record:
        data = _load()
        pending_conflict = None
        if conflicts and isinstance(bundle, dict) and bundle.get("app") == "mangjuan":
            try:
                pending_conflict = {"base": backup_name, "remote": encrypt_bundle(bundle, data["sync_key"]),
                           "direction": direction, "url": url, "provider": provider,
                           "at": int(time.time()),
                           "conflicts": [{"id": c.get("id"), "kind": c.get("kind"),
                                          "label": c.get("label"), "local_ts": c.get("local_ts", 0),
                                          "remote_ts": c.get("remote_ts", 0)} for c in conflicts]}
            except Exception:  # noqa: BLE001
                pending_conflict = None
        data.update({"last_sync": int(time.time()), "last_direction": direction,
                     "last_error": "", "pending_conflicts": pending_conflict})
        _save(data)
    return {"ok": True, "direction": direction, "provider": provider, "url": url,
            "summary": summary, "userdata": user_result,
            "conflicts": conflicts, "conflict_count": conflict_count,
            "applied": applied, "skipped": skipped, "conflict": conflict_count,
            "conflict_policy": conflict_policy,
            "sources_applied": sources_applied, "source_prefs_preserved": not sources_applied,
            "backup": backup_name, "fingerprint": _fingerprint(data.get("sync_key") or "")}


def _github_gist_push(data, token, bundle):
    payload = {"description": GIST_DESC, "public": False,
               "files": {GIST_FILE: {"content": json.dumps(bundle, ensure_ascii=False, indent=1)}}}
    gist_id = data.get("github_gist_id") or ""
    if gist_id:
        response = _http("PATCH", f"https://api.github.com/gists/{gist_id}",
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                         json_body=payload)
        result = _json(response)
    else:
        # 先找本账号里同名的旧 Gist，避免每台设备重复创建。
        try:
            response = _http("GET", "https://api.github.com/gists",
                             headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                             params={"per_page": 100})
            for row in _json(response):
                if row.get("description") == GIST_DESC and GIST_FILE in (row.get("files") or {}):
                    gist_id = row.get("id")
                    break
        except Exception:  # noqa: BLE001
            gist_id = ""
        if gist_id:
            response = _http("PATCH", f"https://api.github.com/gists/{gist_id}",
                             headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                             json_body=payload)
            result = _json(response)
        else:
            response = _http("POST", "https://api.github.com/gists",
                             headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                             json_body=payload)
            result = _json(response)
    return {"id": result.get("id") or gist_id, "url": result.get("html_url") or "",
            "updated": result.get("updated_at") or ""}


def _github_gist_pull(data, token):
    gist_id = data.get("github_gist_id") or ""
    if not gist_id:
        response = _http("GET", "https://api.github.com/gists",
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                         params={"per_page": 100})
        for row in _json(response):
            if row.get("description") == GIST_DESC and GIST_FILE in (row.get("files") or {}):
                gist_id = row.get("id")
                break
    if not gist_id:
        raise RuntimeError("云端还没有同步记录，先点「上传本机」")
    response = _http("GET", f"https://api.github.com/gists/{gist_id}",
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    row = _json(response)
    content = ((row.get("files") or {}).get(GIST_FILE) or {}).get("content")
    if not content:
        content = ((row.get("files") or {}).get(GIST_FILE) or {}).get("raw_url")
        if content:
            content = _http("GET", content, headers={"Authorization": f"Bearer {token}"}).content.decode("utf-8", "ignore")
    if not content:
        raise RuntimeError("Gist 里没有 mangjuan-sync.json")
    return gist_id, json.loads(content), row.get("html_url") or ""


def _gitlab_snippet_push(data, token, bundle):
    body = json.dumps(bundle, ensure_ascii=False, indent=1)
    snippet_id = data.get("gitlab_snippet_id") or ""
    if snippet_id:
        response = _http("PUT", f"https://gitlab.com/api/v4/snippets/{snippet_id}",
                         headers={"PRIVATE-TOKEN": token},
                         data={"content": body, "title": GIST_DESC})
        result = _json(response)
    else:
        response = _http("POST", "https://gitlab.com/api/v4/snippets",
                         headers={"PRIVATE-TOKEN": token},
                         data={"title": GIST_DESC, "file_name": GIST_FILE,
                               "content": body, "visibility": "private"})
        result = _json(response)
    return {"id": str(result.get("id") or snippet_id), "url": result.get("web_url") or "",
            "updated": result.get("updated_at") or ""}


def _gitlab_snippet_pull(data, token):
    snippet_id = data.get("gitlab_snippet_id") or ""
    if not snippet_id:
        response = _http("GET", "https://gitlab.com/api/v4/snippets",
                         headers={"PRIVATE-TOKEN": token}, params={"per_page": 100})
        for row in _json(response):
            if row.get("title") == GIST_DESC:
                snippet_id = str(row.get("id"))
                break
    if not snippet_id:
        raise RuntimeError("GitLab 云端还没有同步记录，先点「上传本机」")
    content = _http("GET", f"https://gitlab.com/api/v4/snippets/{snippet_id}/raw",
                    headers={"PRIVATE-TOKEN": token}).content.decode("utf-8", "ignore")
    return snippet_id, json.loads(content), ""


def _webdav_target(data):
    base = (data.get("webdav_url") or "").rstrip("/")
    return base + "/" + WEBDAV_FILE


def _webdav_push(data, bundle):
    body = json.dumps(bundle, ensure_ascii=False, indent=1).encode("utf-8")
    auth = (data.get("webdav_user") or "", data.get("webdav_password") or "")
    response = _http("PUT", _webdav_target(data),
                     headers={"Authorization": _basic(auth), "Content-Type": "application/json"},
                     data=body)
    return {"id": "", "url": data.get("webdav_url") or "", "status": response.status_code}


def _webdav_pull(data):
    response = _http("GET", _webdav_target(data),
                     headers={"Authorization": _basic((data.get("webdav_user") or "",
                                                       data.get("webdav_password") or ""))})
    body = response.content.decode("utf-8", "ignore")
    return "", json.loads(body), data.get("webdav_url") or ""


def _basic(auth):
    import base64
    raw = f"{auth[0]}:{auth[1]}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def sync_push(conflict_policy="last_write_wins", apply_sources=False):
    """上传本机数据到云端。

    alpha.7：``conflict_policy`` 随包记录并在响应里回显，供接收端/旧端保持一致策略；
    ``apply_sources`` 仅说明本机包是否携带来源偏好（push 本身不覆盖本机），响应形状
    与 pull 对齐：``applied / skipped / conflict`` 均为 0。
    """
    conflict_policy = str(conflict_policy or "last_write_wins").strip().lower()
    if conflict_policy not in {"last_write_wins", "prefer_local", "prefer_remote"}:
        conflict_policy = "last_write_wins"
    data = _ensure_keys(_load())
    provider = data.get("provider") or ""
    backup_name = _backup("before-push")
    bundle = _bundle(data)
    envelope = encrypt_bundle(bundle, data.get("sync_key") or "")
    if provider == "github":
        result = _github_gist_push(data, data.get("token") or "", envelope)
        data["github_gist_id"] = result["id"]
        url = result["url"]
    elif provider == "gitlab":
        result = _gitlab_snippet_push(data, data.get("token") or "", envelope)
        data["gitlab_snippet_id"] = result["id"]
        url = result["url"]
    elif provider == "webdav":
        result = _webdav_push(data, envelope)
        url = result["url"]
    else:
        raise RuntimeError("还没有绑定同步账号")
    data = _load()
    data.update({"last_sync": int(time.time()), "last_direction": "push", "last_error": "",
                 "last_conflict_policy": conflict_policy})
    _save(data)
    return {"ok": True, "direction": "push", "provider": provider, "url": url,
            "remote_id": result.get("id") or "", "summary": _summary(bundle),
            "encrypted": True, "backup": backup_name,
            "conflict_policy": conflict_policy, "apply_sources": bool(apply_sources),
            "applied": 0, "skipped": 0, "conflict": 0,
            "fingerprint": _fingerprint(data.get("sync_key") or "")}


def sync_pull(choices=None, conflict_policy="last_write_wins", apply_sources=False):
    data = _ensure_keys(_load())
    provider = data.get("provider") or ""
    if provider == "github":
        gist_id, payload, url = _github_gist_pull(data, data.get("token") or "")
        data["github_gist_id"] = gist_id
    elif provider == "gitlab":
        snippet_id, payload, url = _gitlab_snippet_pull(data, data.get("token") or "")
        data["gitlab_snippet_id"] = snippet_id
    elif provider == "webdav":
        _, payload, url = _webdav_pull(data)
    else:
        raise RuntimeError("还没有绑定同步账号")
    try:
        remote_bundle = decrypt_bundle(payload, data.get("sync_key") or "")
    except Exception as exc:  # noqa: BLE001
        data = _load()
        data["last_error"] = network.redact(str(exc))[:240]
        _save(data)
        raise
    if remote_bundle.get("app") != "mangjuan":
        raise RuntimeError("云端文件不是漫卷同步包")
    backup_name = _backup("before-pull")
    result = _apply_remote(remote_bundle, choices=choices, backup_name=backup_name,
                           direction="pull", url=url, provider=provider,
                           conflict_policy=conflict_policy, apply_sources=apply_sources)
    result["conflicts"] = result.get("conflicts") or []
    data = _load()
    data["last_conflict_policy"] = conflict_policy
    _save(data)
    return result


# ---- 3.12.0：局域网直连 / 二维码配对 ----

def _local_ips():
    ips = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def _lan_request(method, url, *, params=None, headers=None, json_body=None, timeout=20):
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.request(method, url, params=params, headers=headers or {},
                                   json=json_body, timeout=timeout)
        if response.status_code >= 400:
            detail = ""
            try:
                detail = response.json().get("error") or ""
            except ValueError:
                detail = response.text[:200]
            raise RuntimeError(detail or f"HTTP {response.status_code}")
        return response.json()
    finally:
        session.close()


def pairing_info(port=8765):
    """生成本机局域网配对信息：二维码 + 配对码 + 局域网地址。仅在用户点配对时返回。"""
    data = _ensure_keys(_load())
    code = _pair_code(data["sync_key"])
    fp = _fingerprint(data["sync_key"])
    ips = _local_ips()
    host = ips[0] if ips else "127.0.0.1"
    payload = f"mjpair://pair?host={host}&port={int(port)}&code={code}&fp={fp}"
    urls = [f"http://{ip}:{int(port)}" for ip in (ips or ["127.0.0.1"])]
    return {"ok": True, "device_id": data["device_id"], "fingerprint": fp,
            "pairing_code": code, "host": host, "port": int(port),
            "lan_urls": urls, "qr_payload": payload, "qr_svg": _qr_svg(payload),
            "note": "另一台设备在同一局域网打开设置页，输入配对码或扫描二维码即可建立加密同步；配对码等同密钥，请勿外传。"}


def pair_device(payload="", code="", host="", port=0):
    """桌面/手机局域网配对：解析配对码或 mjpair:// 载荷，验证对端可达后保存为同步节点。"""
    raw = str(payload or "").strip()
    fp_given = ""
    if raw.startswith("mjpair://"):
        parsed = urlsplit(raw)
        query = parse_qs(parsed.query)
        host = (query.get("host") or [""])[0] or host
        port = int((query.get("port") or ["0"])[0] or port or 8765)
        code = (query.get("code") or [""])[0] or code
        fp_given = (query.get("fp") or [""])[0]
    elif raw and not code and not host:
        code = raw
    key = _key_from_code(code)
    fp = _fingerprint(key)
    if fp_given and fp_given != fp:
        raise RuntimeError("配对二维码校验失败：指纹不一致")
    data = _ensure_keys(_load())
    if not host:
        # 只导入配对码：切换本机同步密钥，用于云端同步或稍后补局域网地址。
        data["sync_key"] = key
        _save(data)
        return {"ok": True, "mode": "key-only", "fingerprint": fp, "account": status()}
    host = str(host).strip()
    if host.startswith(("http://", "https://")):
        base = host.rstrip("/")
    else:
        base = f"http://{host}:{int(port or 8765)}"
    parts = urlsplit(base)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise RuntimeError("局域网配对地址无效")
    try:
        ping = _lan_request("GET", base + "/api/account/lan/ping", params={"code": code},
                            headers={"User-Agent": UA}, timeout=6)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("无法连接对方设备：" + network.redact(str(exc))[:120]) from exc
    if not ping.get("ok") or ping.get("fingerprint") != fp:
        raise RuntimeError("对方设备配对码校验未通过")
    data["sync_key"] = key
    peer = {"url": base, "device_id": ping.get("device_id") or "",
            "fingerprint": fp, "added": int(time.time())}
    peers = [row for row in data.get("peers") or [] if isinstance(row, dict) and row.get("url") != base]
    peers.insert(0, peer)
    data["peers"] = peers[:12]
    _save(data)
    return {"ok": True, "mode": "lan", "peer": peer, "fingerprint": fp, "account": status()}


def lan_verify_code(code):
    data = _ensure_keys(_load())
    try:
        candidate = _key_from_code(code)
    except ValueError:
        return False
    return hmac.compare_digest(candidate, data.get("sync_key") or "")


def lan_export_envelope():
    data = _ensure_keys(_load())
    return encrypt_bundle(_bundle(data), data["sync_key"])


def lan_accept_envelope(envelope, code, conflict_policy="last_write_wins", apply_sources=False):
    if not lan_verify_code(code):
        raise RuntimeError("配对码不正确")
    data = _ensure_keys(_load())
    bundle = decrypt_bundle(envelope, data.get("sync_key") or "")
    if bundle.get("app") != "mangjuan":
        raise RuntimeError("同步包格式不正确")
    backup_name = _backup("before-lan-receive")
    result = _apply_remote(bundle, choices=None, backup_name=backup_name,
                           direction="lan-receive", url="局域网", provider="lan",
                           conflict_policy=conflict_policy, apply_sources=apply_sources)
    result["direction"] = "lan-receive"
    return result


def lan_sync(direction="pull", peer_url="", choices=None, conflict_policy="last_write_wins",
             apply_sources=False):
    data = _ensure_keys(_load())
    peers = [row for row in data.get("peers") or [] if isinstance(row, dict) and row.get("url")]
    if not peers:
        raise RuntimeError("还没有配对局域网设备，先生成二维码并在另一台设备配对")
    peer = next((row for row in peers if peer_url and row.get("url") == peer_url.rstrip("/")), peers[0])
    base = str(peer.get("url") or "").rstrip("/")
    code = _pair_code(data["sync_key"])
    fp = _fingerprint(data["sync_key"])
    if peer.get("fingerprint") and peer.get("fingerprint") != fp:
        raise RuntimeError("配对指纹不一致，请重新配对")
    if direction == "push":
        backup_name = _backup("before-lan-push")
        envelope = encrypt_bundle(_bundle(data), data["sync_key"])
        try:
            remote = _lan_request("POST", base + "/api/account/lan/bundle",
                                  headers={"User-Agent": UA, "X-Mangjuan-Pair": code,
                                           "X-Mangjuan-Conflict-Policy": str(conflict_policy or "last_write_wins"),
                                           "X-Mangjuan-Apply-Sources": "1" if apply_sources else "0"},
                                  json_body=envelope, timeout=60)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("局域网同步失败：" + network.redact(str(exc))[:120]) from exc
        data = _load()
        data.update({"last_sync": int(time.time()), "last_direction": "lan-push", "last_error": ""})
        _save(data)
        return {"ok": True, "direction": "lan-push", "provider": "lan", "url": base,
                "peer": base, "remote": remote, "backup": backup_name,
                "conflict_policy": conflict_policy, "apply_sources": bool(apply_sources),
                "fingerprint": fp}
    try:
        envelope = _lan_request("GET", base + "/api/account/lan/bundle",
                                params={"code": code},
                                headers={"User-Agent": UA, "X-Mangjuan-Pair": code}, timeout=60)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("局域网拉取失败：" + network.redact(str(exc))[:120]) from exc
    bundle = decrypt_bundle(envelope, data["sync_key"])
    if bundle.get("app") != "mangjuan":
        raise RuntimeError("对方设备返回的不是漫卷同步包")
    backup_name = _backup("before-lan-pull")
    result = _apply_remote(bundle, choices=choices, backup_name=backup_name,
                           direction="lan-pull", url=base, provider="lan",
                           conflict_policy=conflict_policy, apply_sources=apply_sources)
    return result


def set_auto(value):
    data = _load()
    data["auto"] = bool(value)
    _save(data)
    return status()


_AUTO_THREAD = None


def _auto_loop():
    """后台自动上传：开启「自动同步」且已绑定账号时，每 10 分钟静默推一次。"""
    while True:
        time.sleep(600)
        data = _load()
        if not data.get("auto") or not data.get("provider"):
            continue
        if not (data.get("token") or data.get("webdav_url")):
            continue
        if time.time() - float(data.get("last_sync") or 0) < 300:
            continue
        try:
            sync_push()
        except Exception as exc:  # noqa: BLE001
            try:
                data = _load()
                data["last_error"] = f"自动同步失败: {type(exc).__name__}: {exc}"[:220]
                _save(data)
            except Exception:  # noqa: BLE001
                pass


def start_auto_sync():
    global _AUTO_THREAD
    if _AUTO_THREAD and _AUTO_THREAD.is_alive():
        return
    _AUTO_THREAD = threading.Thread(target=_auto_loop, name="mangjuan-auto-sync", daemon=True)
    _AUTO_THREAD.start()
