"""MC 百科（mcmod.cn）搜索 + Modrinth / CurseForge 下载安装 mod。"""

import json
import os
import re
import ssl
import threading
import urllib.parse
import urllib.request

from .network.downloader import Downloader

# MC 百科搜索
MCMOD_SEARCH_URL = "https://search.mcmod.cn/s?key={key}"
# Modrinth API
MODRINTH_API = "https://api.modrinth.com/v2/"
# CurseForge 官方 API（搜索 / 文件列表需要 API Key，免费申请：https://console.curseforge.com）
CURSEFORGE_API = "https://api.curseforge.com/v1/"
CURSEFORGE_GAME_ID = 432        # Minecraft
CURSEFORGE_CLASS_MODS = 6       # Mods 分类
CURSEFORGE_LOADER_IDS = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 7}
# cfwidget.com：免 API Key 的 CurseForge 数据镜像（按 slug / 项目 ID 查询文件）
CFWIDGET_API = "https://api.cfwidget.com/minecraft/mc-mods/"
USER_AGENT = "VCL2/1.0 (Minecraft Launcher; mod-search)"

NO_CF_KEY_MSG = (
    "mjmj我忘配置啦awa下个版本修"
)


class McModError(Exception):
    pass


class McModSearcher:
    """通过 MC 百科搜索 mod，并解析可用的 Modrinth 下载入口。"""

    def __init__(self):
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE
        self._lock = threading.Lock()

    def _get(self, url, timeout=30):
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Referer": "https://www.mcmod.cn/"})
        with self._lock:
            with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as resp:
                return resp.read()

    def _get_text(self, url, timeout=30):
        return self._get(url, timeout).decode("utf-8", "replace")

    def _get_json(self, url, timeout=30):
        return json_dumps_loads(self._get(url, timeout))

    def search(self, keyword, limit=15):
        """按关键词搜 MC 百科，返回条目列表。"""
        url = MCMOD_SEARCH_URL.format(key=urllib.parse.quote(keyword))
        try:
            html = self._get_text(url, timeout=30)
        except Exception as e:
            raise McModError(f"搜索失败：{e}")

        items = []
        # 每个 result-item 一个条目
        p = re.compile(r'<div class="result-item">(.*?)(?=<div class="result-item"|<div class="result-page"|$)', re.S)
        for m in p.finditer(html):
            seg = m.group(1)
            link = re.search(
                r'<a[^>]+href="(https://www\.mcmod\.cn/class/(\d+)\.html)"[^>]*>(.*?)</a>', seg, re.S)
            if not link:
                continue
            mod_url = link.group(1)
            mod_id = link.group(2)
            title = re.sub(r"<[^>]+>", "", link.group(3))
            title = re.sub(r"\s+", " ", title).strip()
            body = re.search(r'class="body">(.*?)</div>', seg, re.S)
            desc = re.sub(r"<[^>]+>", " ", body.group(1)) if body else ""
            desc = re.sub(r"\s+", " ", desc).strip()
            items.append({
                "title": title,
                "url": mod_url,
                "class_id": mod_id,
                "desc": desc[:160],
            })
            if len(items) >= limit:
                break
        return items

    def get_modrinth_slugs(self, class_url):
        """打开 mod 详情页，提取其 Modrinth 下载入口。"""
        try:
            html = self._get_text(class_url, timeout=30)
        except Exception:
            return []
        # 站外链接里会写出真实 modrinth 地址
        slugs = re.findall(r'https://modrinth\.com/mod/([\w-]+)', html)
        return list(dict.fromkeys(slugs))


def json_dumps_loads(data):
    import json
    return json.loads(data.decode("utf-8"))


class ModrinthClient:
    """Modrinth API 客户端：项目查询、版本匹配。"""

    def __init__(self):
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE

    def _get(self, url, timeout=30):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as resp:
            return resp.read()

    def _get_json(self, url, timeout=30):
        return json_dumps_loads(self._get(url, timeout))

    def project(self, slug):
        return self._get_json(MODRINTH_API + f"project/{slug}")

    def project_versions(self, project_id):
        return self._get_json(MODRINTH_API + f"project/{project_id}/version")

    def pick(self, slug, mc_version, loader="fabric"):
        """返回该项目匹配 mc_version+loader 的主文件 (filename, url, size) 或 None。"""
        proj = self.project(slug)
        versions = self.project_versions(proj["id"])
        for v in versions:
            if mc_version not in (v.get("game_versions") or []):
                continue
            if loader not in (v.get("loaders") or []):
                continue
            for f in v.get("files", []):
                if f.get("primary") and f.get("url"):
                    return f.get("filename"), f.get("url"), f.get("size", 0), v.get("version_number")
            for f in v.get("files", []):
                fn = f.get("filename", "")
                if (fn.endswith(".jar") or fn.endswith(".zip")) and f.get("url"):
                    return fn, f.get("url"), f.get("size", 0), v.get("version_number")
        return None


def forgecdn_url(file_id, filename):
    """用文件 ID 拼 forgecdn 直链（官方 API 偶尔不给 downloadUrl 时兜底）。"""
    return "https://mediafilez.forgecdn.net/files/%d/%d/%s" % (
        int(file_id) // 1000, int(file_id) % 1000, urllib.parse.quote(filename))


def cf_search_url(keyword, limit=15, game_version=None, loader="fabric"):
    """构造 CurseForge 官方搜索地址（供测试与调试用）。"""
    params = [("gameId", CURSEFORGE_GAME_ID),
              ("classId", CURSEFORGE_CLASS_MODS),
              ("searchFilter", keyword),
              ("sortField", 2), ("sortOrder", "desc"),
              ("pageSize", str(limit))]
    if game_version:
        params.append(("gameVersion", game_version))
    if loader:
        params.append(("modLoaderType",
                       CURSEFORGE_LOADER_IDS.get(loader.lower(), 4)))
    return CURSEFORGE_API + "mods/search?" + urllib.parse.urlencode(params)


def cf_files_url(mod_id, game_version=None, loader="fabric", page_size=50):
    """构造 CurseForge 官方文件列表地址。"""
    params = [("pageSize", str(page_size))]
    if game_version:
        params.append(("gameVersion", game_version))
    if loader:
        params.append(("modLoaderType",
                       CURSEFORGE_LOADER_IDS.get(loader.lower(), 4)))
    return CURSEFORGE_API + "mods/%s/files?" % mod_id + urllib.parse.urlencode(params)


class CurseForgeClient:
    """CurseForge 官方 API 客户端：搜索与文件匹配，需要 API Key。"""

    def __init__(self, api_key=""):
        self.api_key = (api_key or os.environ.get("CURSEFORGE_API_KEY") or "").strip()
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE

    @property
    def has_key(self):
        return bool(self.api_key)

    def _get_json(self, url, timeout=30):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "x-api-key": self.api_key,
        })
        with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def search(self, keyword, limit=15, game_version=None, loader="fabric"):
        """按关键词搜索 CurseForge，返回与 MC 百科同构的条目列表。"""
        if not self.has_key:
            raise McModError(NO_CF_KEY_MSG)
        try:
            data = self._get_json(cf_search_url(keyword, limit, game_version, loader))
        except Exception as e:
            raise McModError(f"CurseForge 搜索失败：{e}")
        items = []
        for m in data.get("data") or []:
            slug = m.get("slug") or ""
            link = ((m.get("links") or {}).get("website")
                    or "https://www.curseforge.com/minecraft/mc-mods/" + slug)
            items.append({
                "title": m.get("name") or slug,
                "url": link,
                "desc": (m.get("summary") or "")[:160],
                "id": m.get("id"),
                "slug": slug,
                "source": "curseforge",
            })
        return items

    def pick(self, mod_id, mc_version, loader="fabric"):
        """返回匹配 mc_version + loader 的主文件 (filename, url, size, version) 或 None。

        文件按 release > beta > alpha 优先，同类里取最新的。
        """
        try:
            data = self._get_json(cf_files_url(mod_id, mc_version, loader))
        except Exception as e:
            raise McModError(f"CurseForge 文件列表获取失败：{e}")
        files = data.get("data") or []
        # releaseType: 1=release 2=beta 3=alpha
        for want in (1, 2, 3):
            for f in files:
                if f.get("releaseType", 1) != want:
                    continue
                fn = f.get("fileName") or ""
                if not (fn.endswith(".jar") or fn.endswith(".zip")):
                    continue
                url = f.get("downloadUrl")
                if not url and f.get("id"):
                    url = forgecdn_url(f["id"], fn)
                if not url:
                    continue
                return fn, url, f.get("fileLength", 0), f.get("displayName") or fn
        return None


class CfWidgetClient:
    """cfwidget.com 客户端：免 API Key 按 slug / 项目 ID 解析 CurseForge 文件。"""

    def __init__(self):
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE

    def project(self, slug_or_id, timeout=30):
        req = urllib.request.Request(
            CFWIDGET_API + urllib.parse.quote(str(slug_or_id)),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def pick(self, slug_or_id, mc_version, loader="fabric"):
        """挑匹配 mc_version + loader 的文件，返回 (filename, url, size, version) 或 None。

        cfwidget 的 files[].versions 同时含 MC 版本号与加载器名（如 "1.21.1"、"Fabric"）。
        """
        try:
            proj = self.project(slug_or_id)
        except Exception as e:
            raise McModError(f"CurseForge 项目查询失败：{e}")
        loader_l = (loader or "fabric").lower()
        mc_l = (mc_version or "").lower()
        candidates = []
        for f in proj.get("files") or []:
            vers = [str(v).lower() for v in (f.get("versions") or [])]
            if loader_l not in vers:
                continue
            if mc_l and mc_l not in vers:
                continue
            fn = f.get("name") or ""
            if not (fn.endswith(".jar") or fn.endswith(".zip")):
                continue
            if not f.get("id"):
                continue
            candidates.append(f)
        if not candidates:
            return None
        # 先按上传时间倒序，再按 release > beta > alpha 稳定排序
        candidates.sort(key=lambda f: str(f.get("uploaded_at") or ""), reverse=True)
        rank = {"release": 0, "beta": 1, "alpha": 2}
        candidates.sort(key=lambda f: rank.get(str(f.get("type") or "").lower(), 3))
        f = candidates[0]
        fn = f["name"]
        return fn, forgecdn_url(f["id"], fn), f.get("filesize", 0), f.get("version") or ""


def curseforge_search(keyword, api_key="", limit=15, game_version=None,
                      loader="fabric"):
    """CurseForge 搜索，返回 (条目列表, 是否退化为 slug 匹配)。

    有 API Key 走官方全文搜索；没有 Key 时退化为按 slug 精确查询（cfwidget 免 Key），
    两种都拿不到结果才报错（错误信息里带申请 Key 的指引）。
    """
    cf = CurseForgeClient(api_key)
    if cf.has_key:
        return cf.search(keyword, limit, game_version, loader), False
    try:
        proj = CfWidgetClient().project(keyword)
    except Exception:
        raise McModError(NO_CF_KEY_MSG)
    slug = _cf_slug_of(proj) or keyword
    url = ((proj.get("urls") or {}).get("curseforge")
           or "https://www.curseforge.com/minecraft/mc-mods/" + slug)
    return [{
        "title": proj.get("title") or keyword,
        "url": url,
        "desc": (proj.get("summary") or "")[:160],
        "id": proj.get("id"),
        "slug": slug,
        "source": "curseforge",
    }], True


def _cf_slug_of(proj):
    url = (proj.get("urls") or {}).get("curseforge") or ""
    return url.rstrip("/").rsplit("/", 1)[-1] if url else ""


def curseforge_pick(item, mc_version, loader="fabric", api_key=""):
    """按搜索结果挑文件：优先官方 API，拿不到再用 cfwidget 兜底。"""
    cf = CurseForgeClient(api_key)
    if cf.has_key and item.get("id"):
        pick = cf.pick(item["id"], mc_version, loader)
        if pick:
            return pick
    slug = item.get("slug")
    if not slug and item.get("url"):
        slug = item["url"].rstrip("/").rsplit("/", 1)[-1]
    if not slug:
        return None
    return CfWidgetClient().pick(slug, mc_version, loader)


class ModInstaller:
    """下载 mod 文件到指定版本的 mods 目录。"""

    def __init__(self, minecraft_dir):
        self.minecraft_dir = minecraft_dir
        self._dl = Downloader(1)
        self._dl.set_ssl_verification(False)

    def mods_dir(self, version_id):
        return os.path.join(self.minecraft_dir, "versions", version_id, "mods")

    def install(self, version_id, filename, url, progress_cb=None):
        dest_dir = self.mods_dir(version_id)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, filename)
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            return dest
        if progress_cb:
            progress_cb(f"正在下载 mod：{filename} ...")
        r = self._dl.download(url, dest)
        if not r.success:
            raise McModError(f"下载 mod 失败：{r.error}")
        return dest
