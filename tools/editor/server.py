#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local writing workspace for the qinna Hugo site.

Runs on http://127.0.0.1:8765 by default.  All mutations are written to the
Hugo site and published with git commit + push.
"""

from __future__ import annotations

import base64
import binascii
import html
import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"


def _detect_base() -> Path:
    """Find the Hugo site root from either tools/editor or a dev workspace."""
    for p in [APP_DIR] + list(APP_DIR.parents):
        if (p / "config" / "_default" / "config.toml").is_file():
            return p
    for p in APP_DIR.parents:
        if (p / ".git").exists():
            return p
    return APP_DIR.parents[1]


BASE = Path(os.environ.get("QINNA_SITE") or _detect_base()).resolve()
DRY_RUN = os.environ.get("QINNA_EDITOR_DRY_RUN") == "1"
HOST = "127.0.0.1"
PORT = int(os.environ.get("QINNA_EDITOR_PORT", "8765"))

CONTENT_POST = BASE / "content" / "post"
CATEGORY_DIR = BASE / "content" / "categories"
UPLOAD_DIR = BASE / "static" / "uploads"
DIARY_DIR = CONTENT_POST / "diary"
NORMAL_DIR = CONTENT_POST / "随笔"

REPO = "pengyize2008/pengyize2008.github.io"
SITE_URL = "https://pengyize.xn--0iv.gay"
ACTIONS_URL = f"https://github.com/{REPO}/actions"

LOG_PATH = Path(os.environ.get("QINNA_EDITOR_LOG") or (APP_DIR / "editor.log"))
logger = logging.getLogger("qinna-editor")


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Licenses
# ---------------------------------------------------------------------------

CC_TYPES = [
    ("by", "署名"),
    ("by-sa", "署名-相同方式共享"),
    ("by-nc", "署名-非商业性使用"),
    ("by-nc-sa", "署名-非商业性使用-相同方式共享"),
    ("by-nd", "署名-禁止演绎"),
    ("by-nc-nd", "署名-非商业性使用-禁止演绎"),
]
CC_VERSIONS = ["4.0", "3.0", "2.5", "2.0", "1.0"]

LICENSES = []
for _code, _zh in CC_TYPES:
    for _ver in CC_VERSIONS:
        _short = f"CC {_code.upper()} {_ver}"
        _url = f"https://creativecommons.org/licenses/{_code}/{_ver}/deed.zh-hans"
        LICENSES.append({
            "key": f"cc-{_code}-{_ver}",
            "label": f"{_short}（{_zh}）",
            "short": _short,
            "group": f"CC {_ver}",
            "url": _url,
            "value": f"本文采用 [{_short}]({_url}) 协议授权",
            "non_cc": False,
        })
LICENSES.extend([
    {
        "key": "cc0-1.0",
        "label": "CC0 1.0（公有领域贡献）",
        "short": "CC0 1.0",
        "group": "其他",
        "url": "https://creativecommons.org/publicdomain/zero/1.0/deed.zh-hans",
        "value": "本文采用 [CC0 1.0（公有领域贡献）]"
                 "(https://creativecommons.org/publicdomain/zero/1.0/deed.zh-hans) 协议授权",
        "non_cc": False,
    },
    {
        "key": "pdm-1.0",
        "label": "公共领域标记 1.0（Public Domain Mark）",
        "short": "公共领域标记 1.0",
        "group": "其他",
        "url": "https://creativecommons.org/publicdomain/mark/1.0/deed.zh-hans",
        "value": "本文采用 [公共领域标记 1.0]"
                 "(https://creativecommons.org/publicdomain/mark/1.0/deed.zh-hans) 标记",
        "non_cc": False,
    },
    {
        "key": "mitnc-1.0",
        "label": "MITNC 1.0（MIT + NO CLAUDE）",
        "short": "MITNC 1.0",
        "group": "其他",
        "url": "https://github.com/the-shop/mitnc/blob/main/versions/MITNC-1.0/LICENSE",
        "value": "本文采用 [MITNC 1.0（MIT + NO CLAUDE）]"
                 "(https://github.com/the-shop/mitnc/blob/main/versions/MITNC-1.0/LICENSE) 协议授权",
        "non_cc": True,
    },
    {
        "key": "all-rights-reserved",
        "label": "保留所有权利（All Rights Reserved）",
        "short": "保留所有权利",
        "group": "其他",
        "url": "",
        "value": "保留所有权利（All Rights Reserved）",
        "non_cc": True,
    },
])
LICENSE_BY_KEY = {x["key"]: x for x in LICENSES}
_LICENSE_MATCH_ORDER = sorted(
    LICENSES,
    key=lambda x: max(len(x["label"]), len(x["short"]), len(x["url"] or "")),
    reverse=True,
)


def license_key_from_value(value) -> str:
    if not value:
        return ""
    s = str(value)
    for lic in _LICENSE_MATCH_ORDER:
        if lic["label"] in s or lic["short"] in s or (lic["url"] and lic["url"] in s):
            return lic["key"]
    return ""


# ---------------------------------------------------------------------------
# Front matter helpers
# ---------------------------------------------------------------------------

FM_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", re.S)


def _parse_scalar(v: str):
    v = v.strip()
    if v == "[]":
        return []
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(x.strip()) for x in inner.split(",")]
    if v.startswith('"') and v.endswith('"'):
        try:
            return json.loads(v)
        except Exception:
            return v[1:-1]
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'")
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.lower() in ("null", "~"):
        return None
    return v


def parse_front_matter(text: str):
    m = FM_RE.match(text)
    if not m:
        return {}, text
    fm_text = m.group(1)
    body = text[m.end():]
    data = {}
    lines = fm_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line or line.startswith((" ", "\t")):
            i += 1
            continue
        key, val = line.split(":", 1)
        key, val = key.strip(), val.strip()
        if val == "":
            items = []
            j = i + 1
            while j < len(lines):
                l = lines[j]
                if not l.strip():
                    j += 1
                    continue
                if l.lstrip().startswith("- "):
                    items.append(_parse_scalar(l.lstrip()[2:].strip()))
                    j += 1
                    continue
                break
            if items:
                data[key] = items
                i = j
                continue
            data[key] = ""
            i += 1
            continue
        data[key] = _parse_scalar(val)
        i += 1
    return data, body


def dump_front_matter(meta: dict, body: str) -> str:
    lines = ["---"]
    for key in ("title", "description", "date", "publishDate", "categories", "tags",
                "slug", "image", "license"):
        if key not in meta:
            continue
        val = meta[key]
        if key in ("categories", "tags"):
            arr = [str(x) for x in (val or [])]
            if arr:
                lines.append(f"{key}:")
                for it in arr:
                    lines.append(f"    - {json.dumps(it, ensure_ascii=False)}")
            else:
                lines.append(f"{key}: []")
        elif key == "date":
            if "T" in str(val):
                lines.append(f"date: {json.dumps(str(val), ensure_ascii=False)}")
            else:
                lines.append(f"date: {val}")
        elif key == "publishDate":
            lines.append(f"publishDate: {json.dumps(str(val), ensure_ascii=False)}")
        else:
            if val is None or val == "":
                continue
            lines.append(f"{key}: {json.dumps(str(val), ensure_ascii=False)}")
    if "draft" in meta:
        lines.append(f"draft: {'true' if meta['draft'] else 'false'}")
    lines.append("---")
    body = body or ""
    if body and not body.endswith("\n"):
        body += "\n"
    return "\n".join(lines) + "\n" + ("\n" if body and not body.startswith("\n") else "") + body


def _normalize_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    return [s] if s else []


def _normalize_date(v) -> str:
    if not v:
        return ""
    s = str(v).strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    return s


def _parse_dt(v):
    """Parse a front-matter date/datetime; naive/date-only values use local timezone."""
    if not v:
        return None
    s = str(v).strip()
    tz = datetime.now().astimezone().tzinfo
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=tz)
        except ValueError:
            return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=tz)
        return d
    except ValueError:
        return None


def _slugify(text: str) -> str:
    s = unicodedata.normalize("NFKD", text)
    s = s.encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


# ---------------------------------------------------------------------------
# Paths / posts
# ---------------------------------------------------------------------------

def iter_post_files():
    if not CONTENT_POST.exists():
        return
    for root, dirs, files in os.walk(CONTENT_POST):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rootp = Path(root)
        if "index.md" in files:
            yield rootp / "index.md"
            dirs[:] = []
            continue
        for f in sorted(files):
            if f == "_index.md" or not f.lower().endswith(".md"):
                continue
            yield rootp / f


def _rel_to_base(p: Path) -> str:
    return p.resolve().relative_to(BASE).as_posix()


def _rel_to_post(p: Path) -> str:
    return p.resolve().relative_to(CONTENT_POST.resolve()).as_posix()


def _resolve_post(pid: str) -> Path:
    if not isinstance(pid, str) or not pid.strip():
        raise ApiError("缺少文章标识", 400)
    rel = pid.replace("\\", "/").strip("/")
    parts = rel.split("/")
    if ".." in parts or rel.startswith("/"):
        raise ApiError("非法的文章路径", 400)
    p = (CONTENT_POST / rel).resolve()
    root = CONTENT_POST.resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise ApiError("非法的文章路径", 400)
    if not p.is_file() or p.suffix.lower() != ".md" or p.name == "_index.md":
        raise ApiError("文章不存在", 404)
    return p


def _post_kind(rel: str) -> str:
    return "diary" if rel.startswith("diary/") else "normal"


def _post_url(p: Path, fm: dict) -> str:
    if fm.get("slug"):
        slug = str(fm["slug"])
    elif p.name == "index.md":
        slug = p.parent.name
    else:
        slug = p.stem
    return "/p/" + urllib.parse.quote(slug, safe="-_.~") + "/"


def _cover_url(p: Path, rel: str, fm: dict) -> str:
    image = str(fm.get("image") or "")
    if not image:
        return ""
    if image.startswith(("http://", "https://", "/")):
        return image
    if p.name == "index.md":
        return "/api/media?id=" + urllib.parse.quote(rel) + "&name=" + urllib.parse.quote(image)
    return ""


def read_post(path: Path, with_content: bool = False):
    rel = _rel_to_post(path)
    text = path.read_text(encoding="utf-8")
    fm, body = parse_front_matter(text)
    default_title = path.parent.name if path.name == "index.md" else path.stem
    title = str(fm.get("title") or default_title).strip()
    date_val = _normalize_date(fm.get("date")) or datetime.fromtimestamp(
        path.stat().st_mtime).strftime("%Y-%m-%d")
    publish_date_raw = str(fm.get("publishDate") or fm.get("publish_date") or "")
    now = datetime.now().astimezone()
    date_dt = _parse_dt(fm.get("date"))
    pub_dt = _parse_dt(publish_date_raw)
    candidates = [d for d in (pub_dt, date_dt) if d is not None]
    effective_dt = max(candidates) if candidates else None
    scheduled = bool(effective_dt and effective_dt > now)
    if scheduled:
        scheduled_for = publish_date_raw if (pub_dt and pub_dt == effective_dt) \
            else str(fm.get("date") or "")
    else:
        scheduled_for = ""
    kind = _post_kind(rel)
    license_value = fm.get("license")
    if isinstance(license_value, bool):
        license_value = ""
    license_value = str(license_value or "")
    cover = _cover_url(path, rel, fm)
    out = {
        "id": rel,
        "title": title,
        "date": date_val,
        "publish_date": publish_date_raw,
        "scheduled": scheduled,
        "scheduled_for": scheduled_for,
        "type": kind,
        "type_label": "日记文章" if kind == "diary" else "普通文章",
        "categories": _normalize_list(fm.get("categories")),
        "tags": _normalize_list(fm.get("tags")),
        "description": str(fm.get("description") or ""),
        "draft": bool(fm.get("draft")),
        "license": license_value,
        "license_key": license_key_from_value(license_value),
        "image": str(fm.get("image") or ""),
        "cover_url": cover,
        "is_bundle": path.name == "index.md",
        "url": _post_url(path, fm),
        "sections": _rel_to_post(path).split("/")[:-1],
    }
    if with_content:
        out["content"] = body.lstrip("\n")
    return out


def list_posts():
    posts = []
    for p in iter_post_files():
        try:
            posts.append(read_post(p))
        except Exception as exc:  # broken file shouldn't take down the list
            logger.warning("fail reading %s: %s", p, exc)
    posts.sort(key=lambda x: (x["date"], x["title"]), reverse=True)
    return posts


def _term_categories():
    """Map category display name -> term directory (if a term file exists)."""
    out = {}
    if not CATEGORY_DIR.exists():
        return out
    for d in sorted(CATEGORY_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        idx = d / "_index.md"
        title = d.name
        if idx.is_file():
            try:
                fm, _ = parse_front_matter(idx.read_text(encoding="utf-8"))
                if fm.get("title"):
                    title = str(fm["title"]).strip()
            except Exception:
                pass
        out.setdefault(title, d)
    return out


def list_categories():
    posts = list_posts()
    counts = Counter()
    for p in posts:
        for c in p["categories"]:
            counts[c] += 1
    terms = _term_categories()
    names = set(counts) | set(terms)
    rows = [{
        "name": n,
        "count": counts.get(n, 0),
        "has_term": n in terms,
    } for n in names]
    rows.sort(key=lambda x: (-x["count"], x["name"]))
    return rows


def _validate_category_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise ApiError("分类名不能为空", 400)
    if len(name) > 30:
        raise ApiError("分类名最多 30 个字符", 400)
    if any(ch in name for ch in '<>:"/\\|?*'):
        raise ApiError('分类名不能包含这些字符：< > : " / \\ | ? *', 400)
    if name in (".", "..") or name.endswith(".") or name.endswith(" "):
        raise ApiError("分类名不能以点或空格结尾", 400)
    return name


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def _find_git() -> str:
    candidates = [
        os.environ.get("QINNA_GIT"),
        r"D:\Git\cmd\git.exe",
        r"C:\Program Files\Git\cmd\git.exe",
        shutil.which("git"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return "git"


GIT = _find_git()


def run_git(args, timeout=180):
    cmd = [GIT, "-C", str(BASE), "-c", "core.quotepath=false"] + [str(a) for a in args]
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise ApiError("git 操作超时，请稍后重试", 504)
    except FileNotFoundError:
        raise ApiError("找不到 git，可设置环境变量 QINNA_GIT 指向 git.exe", 500)
    return r


def _git_error(r, prefix: str):
    msg = (r.stderr or r.stdout or "").strip()
    return ApiError(prefix + ("：" + msg if msg else ""), 502)


def ensure_synced():
    """Fetch and rebase if the remote has new commits (e.g. daily theme update)."""
    if DRY_RUN:
        return
    r = run_git(["fetch", "origin"], timeout=90)
    if r.returncode != 0:
        raise _git_error(r, "同步远端失败")
    r = run_git(["rev-list", "--count", "HEAD..origin/main"])
    if r.returncode == 0 and r.stdout.strip() not in ("", "0"):
        r2 = run_git(["rebase", "origin/main"], timeout=120)
        if r2.returncode != 0:
            run_git(["rebase", "--abort"])
            raise _git_error(r2, "同步远端提交时发生冲突，请手动处理后再试")


def _last_commit_info():
    r = run_git(["log", "-1", "--format=%H%x1f%h%x1f%cI%x1f%s"])
    if r.returncode != 0:
        return None
    parts = r.stdout.strip().split("\x1f")
    if len(parts) < 4:
        return None
    return {"sha": parts[0], "short_sha": parts[1], "time": parts[2], "subject": parts[3]}


def publish_git(message: str, paths=None):
    paths = paths or ["content", "static"]
    if DRY_RUN:
        return {"dry_run": True, "changed": True, "message": message, "sha": "dry-run"}
    r = run_git(["add", "-A", "--"] + paths)
    if r.returncode != 0:
        raise _git_error(r, "git add 失败")
    r = run_git(["diff", "--cached", "--quiet"])
    if r.returncode == 0:
        info = _last_commit_info() or {}
        return {"changed": False, **info, "message": message}
    r = run_git(["commit", "-m", message], timeout=90)
    if r.returncode != 0:
        raise _git_error(r, "git commit 失败")
    push_ok = False
    last_err = None
    for attempt in range(2):
        r = run_git(["push", "origin", "main"], timeout=180)
        if r.returncode == 0:
            push_ok = True
            break
        last_err = r
        if attempt == 0:
            try:
                ensure_synced()
            except ApiError:
                break
    if not push_ok:
        raise _git_error(last_err, "已提交到本地，但推送到 GitHub 失败")
    info = _last_commit_info() or {}
    return {"changed": True, "message": message, **info}


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


def _safe_filename(name: str) -> str:
    name = Path(str(name)).name.strip() or "image"
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", name)
    stem, ext = os.path.splitext(name)
    stem = stem.strip(". ") or "image"
    return stem[:60] + ext.lower()


def save_upload(payload: dict):
    filename = _safe_filename(payload.get("filename") or "image.png")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_IMAGE_EXT:
        raise ApiError("只支持 png / jpg / jpeg / gif / webp / svg / bmp 图片", 400)
    data = payload.get("data") or ""
    if isinstance(data, str) and data.startswith("data:") and "," in data:
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        raise ApiError("图片数据无效", 400)
    if not raw:
        raise ApiError("图片内容为空", 400)
    if len(raw) > 20 * 1024 * 1024:
        raise ApiError("单张图片不能超过 20 MB", 413)
    group = uuid.uuid4().hex[:10]
    dest_dir = UPLOAD_DIR / group
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    n = 1
    while dest.exists():
        n += 1
        dest = dest_dir / f"{Path(filename).stem}-{n}{ext}"
    dest.write_bytes(raw)
    url = f"/uploads/{group}/{dest.name}"
    return {"url": url, "group": group, "filename": dest.name}


def _resolve_upload_url(url: str) -> Path:
    if not isinstance(url, str) or not url.startswith("/uploads/"):
        raise ApiError("无效的图片地址", 400)
    rel = urllib.parse.unquote(url[len("/uploads/"):]).lstrip("/")
    p = (UPLOAD_DIR / rel).resolve()
    try:
        p.relative_to(UPLOAD_DIR.resolve())
    except ValueError:
        raise ApiError("无效的图片地址", 400)
    if not p.is_file():
        raise ApiError("图片文件不存在，可能已失效，请重新上传", 404)
    return p


def cleanup_unused_uploads():
    if not UPLOAD_DIR.exists():
        return
    refs = set()
    for md in (BASE / "content").rglob("*.md"):
        try:
            txt = md.read_text(encoding="utf-8")
        except Exception:
            continue
        refs.update(re.findall(r"/uploads/([A-Za-z0-9_-]+)/", txt))
    for d in UPLOAD_DIR.iterdir():
        if d.is_dir() and d.name not in refs:
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# Post mutations
# ---------------------------------------------------------------------------

def _unique_slug(title: str, date_val: str, section_dir: Path) -> str:
    base = _slugify(title)
    if len(base) < 2:
        dpart = str(date_val).split("T")[0]
        dpart = re.sub(r"[^0-9A-Za-z-]", "-", dpart).strip("-") or "post"
        base = f"{dpart}-{uuid.uuid4().hex[:4]}"
    existing = set()
    for p in iter_post_files():
        try:
            fm, _ = parse_front_matter(p.read_text(encoding="utf-8"))
            slug = fm.get("slug") or (p.parent.name if p.name == "index.md" else p.stem)
            existing.add(str(slug))
        except Exception:
            pass
    candidate = base
    i = 1
    while candidate in existing or (section_dir / candidate).exists():
        i += 1
        candidate = f"{base}-{i}"
    return candidate


def save_post(payload: dict):
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ApiError("标题不能为空", 400)
    content = str(payload.get("content") or "")
    kind = payload.get("type") or "diary"
    if kind not in ("diary", "normal"):
        kind = "diary"
    section_dir = DIARY_DIR if kind == "diary" else NORMAL_DIR
    default_cat = "日记" if kind == "diary" else "随笔"
    categories = _normalize_list(payload.get("categories")) or [default_cat]
    tags = _normalize_list(payload.get("tags"))
    description = str(payload.get("description") or "").strip()
    schedule_enabled = payload.get("schedule_enabled") in (True, "true", "1", 1)
    publish_date_val = ""
    if schedule_enabled:
        pub_raw = str(payload.get("publish_at") or "").strip()
        pub_dt = _parse_dt(pub_raw)
        if not pub_dt:
            raise ApiError("定时发布时间格式不正确", 400)
        if pub_dt <= datetime.now().astimezone():
            raise ApiError("定时发布时间必须晚于当前时间", 400)
        iso = pub_dt.isoformat(timespec="seconds")
        date_val = iso
        publish_date_val = iso
    else:
        date_val = _normalize_date(payload.get("date"))
        if not date_val:
            date_val = datetime.now().strftime("%Y-%m-%d")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_val):
            raise ApiError("日期格式应为 YYYY-MM-DD", 400)
    lic_key = str(payload.get("license") or "")
    lic = LICENSE_BY_KEY.get(lic_key)
    if not lic:
        raise ApiError("请选择版权协议（必填）", 400)

    existing_id = str(payload.get("id") or "").strip()
    old_path = None
    old_fm = {}
    old_slug = ""
    old_image = ""
    old_bundle_dir = None
    if existing_id:
        old_path = _resolve_post(existing_id)
        old_text = old_path.read_text(encoding="utf-8")
        old_fm, _ = parse_front_matter(old_text)
        old_is_bundle = old_path.name == "index.md"
        old_slug = str(old_fm.get("slug") or (old_path.parent.name if old_is_bundle else old_path.stem))
        old_image = str(old_fm.get("image") or "")
        if old_is_bundle:
            old_bundle_dir = old_path.parent

    ensure_synced()

    old_path_str = None
    old_dir_str = None
    if existing_id:
        old_path_str = _rel_to_base(old_path)
        if old_path.name == "index.md":
            old_dir_str = _rel_to_base(old_path.parent)

    section_dir.mkdir(parents=True, exist_ok=True)

    # Decide destination path (and move/convert existing file as needed)
    if not existing_id:
        slug = _unique_slug(title, date_val, section_dir)
        bundle_dir = section_dir / slug
        if bundle_dir.exists():
            raise ApiError("目标文章目录已存在，请重试", 409)
        bundle_dir.mkdir(parents=True)
        new_path = bundle_dir / "index.md"
        slug_field = slug
    else:
        old_is_bundle = old_path.name == "index.md"
        image_payload = payload.get("image", None)
        cover_upload = str(payload.get("cover_upload") or "")
        want_cover = bool(cover_upload) or (
            isinstance(image_payload, str) and image_payload.startswith("/uploads/")
        )
        slug_field = old_slug
        if old_is_bundle:
            src_dir = old_path.parent
            dest_dir = section_dir / src_dir.name
            if dest_dir != src_dir:
                if dest_dir.exists():
                    raise ApiError("目标分区已存在同名文章目录", 409)
                dest_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_dir), str(dest_dir))
            bundle_dir = dest_dir
            new_path = bundle_dir / "index.md"
        else:
            converting = want_cover
            if converting:
                bundle_dir = section_dir / old_path.stem
                if bundle_dir.exists():
                    raise ApiError("目标文章目录已存在，无法转换为图片文章", 409)
                bundle_dir.mkdir(parents=True)
                new_path = bundle_dir / "index.md"
                shutil.move(str(old_path), str(new_path))
            else:
                new_path = section_dir / old_path.name
                if new_path.resolve() != old_path.resolve():
                    if new_path.exists():
                        raise ApiError("目标分区已存在同名文章文件", 409)
                    new_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(old_path), str(new_path))
                bundle_dir = None

    # Cover image handling
    cover_upload = str(payload.get("cover_upload") or "")
    image_payload_present = "image" in payload
    image_payload = payload.get("image", None)
    new_image = old_image if existing_id else ""
    if cover_upload:
        src = _resolve_upload_url(cover_upload)
        if bundle_dir is None:
            raise ApiError("封面图片需要文章目录，请重试", 500)
        fname = f"cover-{uuid.uuid4().hex[:8]}{src.suffix.lower()}"
        shutil.copy2(src, bundle_dir / fname)
        new_image = fname
    elif image_payload_present:
        v = "" if image_payload is None else str(image_payload)
        if v == "":
            new_image = ""
        elif v == old_image:
            new_image = old_image
        elif v.startswith("/uploads/"):
            if bundle_dir is None:
                raise ApiError("封面图片需要文章目录，请重试", 500)
            src = _resolve_upload_url(v)
            fname = f"cover-{uuid.uuid4().hex[:8]}{src.suffix.lower()}"
            shutil.copy2(src, bundle_dir / fname)
            new_image = fname
        else:
            new_image = v

    # Remove an old cover file from the bundle if it was replaced/removed
    if existing_id and old_image and old_image != new_image and bundle_dir is not None:
        if not old_image.startswith(("http://", "https://", "/")):
            old_file = bundle_dir / old_image
            try:
                if old_file.is_file() and old_image not in content:
                    old_file.unlink()
            except OSError:
                pass

    meta = {
        "title": title,
        "description": description,
        "date": date_val,
        "categories": categories,
        "tags": tags,
        "slug": slug_field,
        "image": new_image,
        "license": lic["value"],
        "draft": False,
    }
    if publish_date_val:
        meta["publishDate"] = publish_date_val
    with open(new_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_front_matter(meta, content))

    cleanup_unused_uploads()

    is_sched = bool(publish_date_val)
    if not existing_id:
        message = ("预发布文章：" if is_sched else "发布文章：") + title
    else:
        message = ("更新预发布文章：" if is_sched else "更新文章：") + title
    pub = publish_git(message, paths=["content", "static"])
    post = read_post(new_path)
    return {"ok": True, "created": not bool(existing_id), "post": post,
            "publish": pub, "live_url": SITE_URL.rstrip("/") + post["url"]}


def delete_post(pid: str):
    p = _resolve_post(pid)
    post = read_post(p, with_content=True)
    ensure_synced()
    title = post["title"]
    if p.name == "index.md":
        target = p.parent
        if target.exists():
            shutil.rmtree(target)
    else:
        p.unlink(missing_ok=True)
    cleanup_unused_uploads()
    pub = publish_git("删除文章：" + title, paths=["content", "static"])
    return {"ok": True, "deleted": post["id"], "title": title, "publish": pub}


def create_category(payload: dict):
    name = _validate_category_name(payload.get("name"))
    existing = {c["name"] for c in list_categories()}
    if name in existing:
        raise ApiError("分类已存在", 409)
    ensure_synced()
    term_dir = CATEGORY_DIR / name
    if term_dir.exists():
        raise ApiError("分类目录已存在", 409)
    term_dir.mkdir(parents=True, exist_ok=True)
    with open(term_dir / "_index.md", "w", encoding="utf-8", newline="\n") as f:
        f.write("---\n" + f"title: {json.dumps(name, ensure_ascii=False)}\n" + "---\n")
    pub = publish_git("新建分类：" + name, paths=["content/categories"])
    return {"ok": True, "name": name, "categories": list_categories(), "publish": pub}


def delete_category(name: str):
    name = (name or "").strip()
    if not name:
        raise ApiError("缺少分类名", 400)
    posts = list_posts()
    used = [p for p in posts if name in p["categories"]]
    if used:
        raise ApiError(f"该分类下还有 {len(used)} 篇文章，不能删除", 409)
    terms = _term_categories()
    candidates = [d for n, d in terms.items() if n == name or d.name == name]
    if not candidates:
        raise ApiError("分类不存在", 404)
    ensure_synced()
    for d in candidates:
        if d.is_dir():
            shutil.rmtree(d)
    pub = publish_git("删除分类：" + name, paths=["content/categories"])
    return {"ok": True, "name": name, "categories": list_categories(), "publish": pub}


# ---------------------------------------------------------------------------
# Status / GitHub Actions
# ---------------------------------------------------------------------------

_actions_cache = {"at": 0.0, "runs": None}


def _fetch_actions_runs():
    now = time.time()
    if _actions_cache["runs"] is not None and now - _actions_cache["at"] < 3:
        return _actions_cache["runs"]
    url = f"https://api.github.com/repos/{REPO}/actions/runs?per_page=20"
    req = urllib.request.Request(url, headers={
        "User-Agent": "qinna-editor",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    runs = data.get("workflow_runs") or []
    _actions_cache["runs"] = runs
    _actions_cache["at"] = now
    return runs


def _pick_action_run(sha: str | None):
    runs = _fetch_actions_runs()
    candidates = [
        r for r in runs
        if (r.get("name") == "Build and deploy"
            or str(r.get("path", "")).endswith("deploy.yml"))
    ]
    if sha:
        candidates = [r for r in candidates if r.get("head_sha") == sha]
    if not candidates:
        return None
    return candidates[0]


def _check_live(full_url: str, title: str | None):
    try:
        req = urllib.request.Request(full_url, headers={
            "User-Agent": "Mozilla/5.0 (qinna-editor)",
            "Cache-Control": "no-cache",
        })
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = resp.read(3 * 1024 * 1024).decode("utf-8", errors="ignore")
        ok = True
        if title:
            ok = (title in body) or (html.escape(title) in body)
        return {"checked": True, "ok": ok, "url": full_url}
    except Exception as exc:
        return {"checked": False, "ok": None, "url": full_url,
                "error": f"{type(exc).__name__}: {exc}"}


def status_info(sha: str | None = None, live_url: str | None = None,
                title: str | None = None, check_live: bool = False):
    commit = _last_commit_info()
    target_sha = sha or (commit["sha"] if commit else None)
    action = None
    action_error = None
    try:
        run = _pick_action_run(target_sha)
        if run:
            action = {
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "html_url": run.get("html_url"),
                "run_number": run.get("run_number"),
                "updated_at": run.get("updated_at"),
                "created_at": run.get("created_at"),
                "display_title": run.get("display_title"),
                "head_sha": run.get("head_sha"),
            }
    except Exception as exc:
        action_error = f"{type(exc).__name__}: {exc}"
    live = None
    if check_live:
        url = live_url or (SITE_URL.rstrip("/") + "/")
        if url.startswith("/"):
            url = SITE_URL.rstrip("/") + url
        live = _check_live(url, title)
    return {
        "commit": commit,
        "action": action,
        "action_error": action_error,
        "actions_url": ACTIONS_URL,
        "site_url": SITE_URL,
        "live": live,
        "checked_sha": target_sha,
    }


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

class EditorHandler(BaseHTTPRequestHandler):
    server_version = "QinnaEditor/1.0"

    # --- helpers -----------------------------------------------------------
    def log_message(self, fmt, *args):
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send_bytes(self, data: bytes, ctype: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, obj, status: int = 200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", status)

    def _send_file(self, path: Path):
        if not path.is_file():
            self._send_json({"error": "文件不存在"}, 404)
            return
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix == ".js":
            ctype = "application/javascript"
        elif path.suffix == ".css":
            ctype = "text/css"
        elif path.suffix == ".svg":
            ctype = "image/svg+xml"
        elif path.suffix == ".webp":
            ctype = "image/webp"
        data = path.read_bytes()
        self._send_bytes(data, ctype)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 30 * 1024 * 1024:
            raise ApiError("请求内容过大", 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("请求体不是合法 JSON", 400)

    def _query(self):
        parsed = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        return parsed.path, {k: v[0] for k, v in q.items()}

    def _handle(self, fn):
        try:
            fn()
        except ApiError as exc:
            self._send_json({"error": exc.message}, exc.status)
        except Exception as exc:
            logger.exception("unhandled error")
            self._send_json({"error": "服务器内部错误：" + str(exc)}, 500)

    # --- GET ---------------------------------------------------------------
    def do_GET(self):
        self._handle(self._do_get)

    def _do_get(self):
        path, q = self._query()
        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html")
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            try:
                target.relative_to(STATIC_DIR.resolve())
            except ValueError:
                raise ApiError("非法路径", 400)
            self._send_file(target)
            return
        if path.startswith("/uploads/"):
            rel = urllib.parse.unquote(path[len("/uploads/"):])
            target = (BASE / "static" / "uploads" / rel).resolve()
            try:
                target.relative_to((BASE / "static" / "uploads").resolve())
            except ValueError:
                raise ApiError("非法路径", 400)
            self._send_file(target)
            return
        if path.startswith("/img/"):
            rel = urllib.parse.unquote(path[len("/img/"):])
            for root in (BASE / "assets" / "img", BASE / "static" / "img"):
                try:
                    target = (root / rel).resolve()
                    target.relative_to(root.resolve())
                except (ValueError, OSError):
                    continue
                if target.is_file():
                    self._send_file(target)
                    return
            raise ApiError("文件不存在", 404)
        if path == "/api/ping":
            self._send_json({"ok": True, "app": "qinna-editor", "base": str(BASE),
                             "dry_run": DRY_RUN})
            return
        if path == "/api/bootstrap":
            self._send_json({
                "site_title": "一个芹娜厨的小窝",
                "site_url": SITE_URL,
                "posts": list_posts(),
                "categories": list_categories(),
                "licenses": [
                    {"key": x["key"], "label": x["label"],
                     "short": x["short"], "group": x["group"],
                     "non_cc": x.get("non_cc", False)}
                    for x in LICENSES
                ],
                "types": [
                    {"value": "diary", "label": "日记", "dir": "diary", "default_category": "日记"},
                    {"value": "normal", "label": "普通文章", "dir": "随笔", "default_category": "随笔"},
                ],
            })
            return
        if path == "/api/post":
            pid = q.get("id", "")
            p = _resolve_post(pid)
            self._send_json({"ok": True, "post": read_post(p, with_content=True)})
            return
        if path == "/api/media":
            pid = q.get("id", "")
            name = q.get("name", "")
            p = _resolve_post(pid)
            if not name or "/" in name or "\\" in name or name in (".", ".."):
                raise ApiError("非法文件名", 400)
            if p.name != "index.md":
                raise ApiError("该文章没有资源目录", 404)
            target = p.parent / name
            self._send_file(target)
            return
        if path == "/api/status":
            sha = q.get("sha") or None
            live_url = q.get("url") or None
            title = q.get("title") or None
            check_live = q.get("live") in ("1", "true", "yes")
            self._send_json({"ok": True, **status_info(sha, live_url, title, check_live)})
            return
        raise ApiError("接口不存在", 404)

    # --- POST --------------------------------------------------------------
    def do_POST(self):
        self._handle(self._do_post)

    def _do_post(self):
        path, _ = self._query()
        payload = self._read_json()
        if path == "/api/posts":
            result = save_post(payload)
            self._send_json(result)
            return
        if path == "/api/categories":
            result = create_category(payload)
            self._send_json(result)
            return
        if path == "/api/upload":
            result = save_upload(payload)
            self._send_json({"ok": True, **result})
            return
        if path == "/api/shutdown":
            self._send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        raise ApiError("接口不存在", 404)

    # --- DELETE ------------------------------------------------------------
    def do_DELETE(self):
        self._handle(self._do_delete)

    def _do_delete(self):
        path, q = self._query()
        if path == "/api/posts":
            result = delete_post(q.get("id", ""))
            self._send_json(result)
            return
        if path == "/api/categories":
            result = delete_category(q.get("name", ""))
            self._send_json(result)
            return
        raise ApiError("接口不存在", 404)


class EditorServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def setup_logging():
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        root.addHandler(fh)
    except Exception:
        pass
    if sys.stdout is not None and getattr(sys.stdout, "isatty", lambda: False)():
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        root.addHandler(sh)


def main():
    setup_logging()
    logger.info("starting qinna editor on %s:%s (site=%s, dry_run=%s)",
                HOST, PORT, BASE, DRY_RUN)
    httpd = EditorServer((HOST, PORT), EditorHandler)
    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
