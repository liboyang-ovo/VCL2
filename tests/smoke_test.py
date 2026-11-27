#!/usr/bin/env python3
"""离线冒烟测试：不联网，验证参数构建、规则判断、配置读写等核心逻辑。

运行：
    python tests/smoke_test.py
"""

import json
import os
import shutil
import sys
import tempfile

# 允许从仓库根目录直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from minecraft_launcher.config import LauncherConfig                 # noqa: E402
from minecraft_launcher.libraries import Rule, _matches_os           # noqa: E402
from minecraft_launcher.version import VersionJSON                   # noqa: E402
from minecraft_launcher.game_launcher import GameLauncher            # noqa: E402
from minecraft_launcher.java import JavaManager                      # noqa: E402
from minecraft_launcher.auth import offline_uuid                     # noqa: E402
from minecraft_launcher.network.downloader import Downloader  # noqa: E402
import minecraft_launcher.config as cfgmod                                # noqa: E402
import minecraft_launcher.sysinfo as sysinfo_mod                         # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  ok   %s" % name)
    else:
        FAIL.append("%s %s" % (name, detail))
        print("  FAIL %s %s" % (name, detail))


class FakeDownloader:
    mirror = "official"

    def download(self, *a, **k):
        raise AssertionError("离线测试不应该发起下载")


class FakeJava:
    def resolve(self, *a, **k):
        return "java"


class FakeLibManager:
    def __init__(self, mc_dir):
        self.minecraft_dir = mc_dir
        self.libraries_root = os.path.join(mc_dir, "libraries")

    def ensure_libraries(self, version_j, progress_cb=None):
        return []

    def native_classpath(self, version_j):
        return [os.path.join(self.libraries_root, "natives", "lwjgl-natives.jar")]

    def extract_natives(self, version_id, version_j, progress_cb=None):
        return None


VERSION_JSON = {
    "id": "1.21.1",
    "type": "release",
    "mainClass": "net.minecraft.client.main.Main",
    "assets": "17",
    "assetIndex": {"id": "17", "url": "http://x/17.json", "sha1": "a", "size": 1},
    "downloads": {"client": {"url": "http://x/c.jar", "sha1": "b", "size": 1}},
    "javaVersion": {"component": "java-runtime-delta", "majorVersion": 21},
    "arguments": {
        "game": [
            "--username", "${auth_player_name}",
            "--version", "${version_name}",
            "--gameDir", "${game_directory}",
            "--assetsDir", "${assets_root}",
            "--assetIndex", "${assets_index_name}",
            "--uuid", "${auth_uuid}",
            "--accessToken", "${auth_access_token}",
            {"rules": [{"action": "allow", "features": {"has_custom_resolution": True}}],
             "value": ["--width", "${resolution_width}", "--height", "${resolution_height}"]},
        ],
        "jvm": [
            "-Djava.library.path=${natives_directory}",
            "-Djna.tmpdir=${natives_directory}",
            "-cp", "${classpath}",
            "-DlibraryDirectory=${library_directory}",
        ],
    },
    "libraries": [],
}


def test_rules():
    print("[规则判断]")
    check("windows allow", Rule.passes([{"action": "allow", "os": {"name": "windows"}}]) ==
          (_matches_os({"name": "windows"})))
    check("空规则 = 允许", Rule.passes(None) is True)
    check("osx 规则在 windows 上不匹配",
          Rule.passes([{"action": "allow", "os": {"name": "osx"}}]) is False)
    check("features 未启用时排除",
          Rule.passes([{"action": "allow", "features": {"has_custom_resolution": True}}],
                      {}) is False)
    check("features 启用时包含",
          Rule.passes([{"action": "allow", "features": {"has_custom_resolution": True}}],
                      {"has_custom_resolution": True}) is True)


def test_offline_uuid():
    print("[离线 UUID]")
    u1 = offline_uuid("Steve")
    u2 = offline_uuid("Steve")
    check("稳定", u1 == u2, u1)
    check("格式", len(u1) == 36 and u1.count("-") == 4, u1)
    check("不同名字不同 UUID", offline_uuid("Alex") != u1)


def test_config(tmp):
    print("[配置读写]")
    path = os.path.join(tmp, "launcher.json")
    cfg = LauncherConfig(path)
    check("默认内存", cfg["max_ram"] == 2048, cfg["max_ram"])
    cfg["max_ram"] = 4096
    cfg.save()
    cfg2 = LauncherConfig(path)
    check("持久化", cfg2["max_ram"] == 4096, cfg2["max_ram"])
    cfg2["unknown_key"] = 1
    check("未知键被忽略", "unknown_key" not in cfg2.data)


def test_build_command(tmp):
    print("[启动参数构建]")
    mc_dir = os.path.join(tmp, "mc")
    os.makedirs(os.path.join(mc_dir, "versions", "1.21.1"), exist_ok=True)
    with open(os.path.join(mc_dir, "versions", "1.21.1", "1.21.1.jar"), "wb") as f:
        f.write(b"fake")

    cfg = LauncherConfig(os.path.join(tmp, "c.json"))
    cfg["custom_resolution"] = False
    launcher = GameLauncher(mc_dir, cfg, FakeDownloader())
    launcher.lib_mgr = FakeLibManager(mc_dir)
    launcher.java_mgr = FakeJava()
    vj = VersionJSON(VERSION_JSON)
    profile = {"name": "Steve", "uuid": offline_uuid("Steve"),
               "access_token": "0", "msa": False}

    cmd = launcher.build_command(vj, profile, "java.exe")
    joined = " ".join(cmd)
    check("主类存在", "net.minecraft.client.main.Main" in cmd, joined)
    check("classpath 含客户端 jar", "1.21.1.jar" in joined)
    check("classpath 含 natives jar", "lwjgl-natives.jar" in joined)
    check("玩家名替换", "Steve" in joined)
    check("library_directory 替换", mc_dir.replace("\\", "\\") in joined or "libraries" in joined)
    check("未定义占位符被清空", "${" not in joined, joined)
    check("未开自定义分辨率时不加 --width", "--width" not in cmd, joined)

    cfg["custom_resolution"] = True
    cmd2 = launcher.build_command(vj, profile, "java.exe")
    check("开启后加 --width", "--width" in cmd2, " ".join(cmd2))
    check("分辨率值正确", "854" in cmd2 and "480" in cmd2, " ".join(cmd2))


def test_java_executable(tmp):
    print("[Java 运行时]")
    if os.name == "nt":
        check("Windows 无需可执行位", True)
        return
    mc = os.path.join(tmp, "java-mc")
    exe = os.path.join(mc, "runtime", "java-runtime-test", "bin", "java")
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    with open(exe, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n")
    os.chmod(exe, 0o644)
    jm = JavaManager(mc, None)
    check("修复前没有可执行位", not os.access(exe, os.X_OK))
    got = jm.java_exe_for("java-runtime-test")
    check("返回自带 Java 路径", got == exe, got)
    check("自动补上可执行位", os.access(exe, os.X_OK))


def test_portable_config(tmp):
    print("[便携配置]")
    fake_app = os.path.join(tmp, "app")
    fake_home = os.path.join(tmp, "home")
    os.makedirs(os.path.join(fake_home, ".vcl2"), exist_ok=True)
    os.makedirs(fake_app, exist_ok=True)
    # 老配置放在“用户目录”
    old = os.path.join(fake_home, ".vcl2", "launcher.json")
    with open(old, "w", encoding="utf-8") as f:
        json.dump({"username": "OldUser", "max_ram": 1234}, f)

    saved = (sysinfo_mod.app_dir, os.path.expanduser, os.environ.get("VCL2_HOME"))
    try:
        sysinfo_mod.app_dir = lambda: fake_app
        os.path.expanduser = lambda p: fake_home if p == "~" else p
        os.environ.pop("VCL2_HOME", None)
        os.environ.pop("TIANFUN_HOME", None)
        path = cfgmod.default_config_path()
        check("配置落在程序目录", path.startswith(fake_app), path)
        check("老配置被迁移", os.path.exists(path))
        migrated = json.load(open(path, encoding="utf-8"))
        check("迁移内容正确", migrated.get("username") == "OldUser", migrated)
    finally:
        sysinfo_mod.app_dir, os.path.expanduser, old_env = saved
        if old_env is not None:
            os.environ["VCL2_HOME"] = old_env


def test_download_dedupe():
    print("[下载去重]")
    dl = Downloader(threads=4, mirror="official")
    tasks = [
        ("http://a/x.jar", "libs/x.jar", "sha", 1),
        ("http://a/x.jar", "libs/x.jar", "sha", 1),   # 老版本 JSON 里的重复 natives
        ("http://a/y.jar", "libs/y.jar", "sha", 2),
    ]
    deduped = dl._dedupe(tasks)
    check("重复目标只保留一个", len(deduped) == 2, len(deduped))
    check("保留顺序不变", [t[1] for t in deduped] == ["libs/x.jar", "libs/y.jar"])


def test_curseforge():
    print("[CurseForge]")
    from minecraft_launcher.mcmod import (forgecdn_url, cf_search_url, cf_files_url,
                                          CurseForgeClient, CfWidgetClient, McModError)

    check("forgecdn 直链", forgecdn_url(9575423, "jei.jar") ==
          "https://mediafilez.forgecdn.net/files/9575/423/jei.jar",
          forgecdn_url(9575423, "jei.jar"))
    url = cf_search_url("小地图", limit=5, game_version="1.21.1")
    check("搜索地址 gameId", "gameId=432" in url, url)
    check("搜索地址默认 Fabric", "modLoaderType=4" in url, url)
    check("搜索地址带版本", "gameVersion=1.21.1" in url, url)
    check("关键词已转义", "searchFilter=" in url and " " not in url, url)
    check("文件地址", cf_files_url(123, "1.21.1").startswith(
        "https://api.curseforge.com/v1/mods/123/files?"), cf_files_url(123, "1.21.1"))

    cf = CurseForgeClient("")
    check("无 Key 标记", not cf.has_key)
    try:
        cf.search("jei")
        check("无 Key 时拒绝搜索", False)
    except McModError as e:
        check("无 Key 时拒绝搜索", "console.curseforge.com" in str(e), str(e))

    # cfwidget 挑文件：Fabric + 版本过滤、release 优先于更新的 beta、拼直链
    fake = {"files": [
        {"id": 1002003, "name": "mod-1.21.1-forge.jar", "type": "release",
         "versions": ["1.21.1", "Forge"], "filesize": 10,
         "uploaded_at": "2024-01-01", "version": "1.0"},
        {"id": 4005006, "name": "mod-1.21.1-beta.jar", "type": "beta",
         "versions": ["1.21.1", "Fabric"], "filesize": 20,
         "uploaded_at": "2024-06-01", "version": "2.0"},
        {"id": 7008009, "name": "mod-1.21.1-fabric.jar", "type": "release",
         "versions": ["1.21.1", "Fabric"], "filesize": 30,
         "uploaded_at": "2024-03-01", "version": "1.5"},
    ]}
    cw = CfWidgetClient()
    cw.project = lambda slug_or_id, timeout=30: fake
    pick = cw.pick("mod", "1.21.1", "fabric")
    check("挑到 Fabric 文件", pick is not None and pick[0] == "mod-1.21.1-fabric.jar", pick)
    check("release 优先于更新的 beta", pick is not None and pick[0].endswith("fabric.jar"), pick)
    check("直链按文件 ID 拼出", pick is not None and
          pick[1] == "https://mediafilez.forgecdn.net/files/7008/9/mod-1.21.1-fabric.jar",
          pick and pick[1])
    check("版本不匹配返回空", cw.pick("mod", "1.20.1", "fabric") is None)
    check("加载器不匹配返回空", cw.pick("mod", "1.21.1", "quilt") is None)


def test_ms_login():
    print("[微软登录]")
    import threading
    from minecraft_launcher import ms_login

    check("平台判断不再误伤 Linux", ms_login._WINDOWS == (sys.platform == "win32"))
    check("读窗口标题不抛异常", isinstance(ms_login._window_titles(), list))
    url = "https://login.live.com/oauth20_desktop.srf?code=M.R3_ABC-1&lc=1033"
    check("从完整 URL 提取", ms_login.extract_code(url) == "M.R3_ABC-1",
          ms_login.extract_code(url))
    check("从 code= 片段提取", ms_login.extract_code("srf?code=XYZ&lc=1033") == "XYZ")
    check("纯授权码直接用", ms_login.extract_code("abc123") == "abc123")
    check("无 code 的地址返回空", ms_login.extract_code("https://example.com/x") is None)
    check("空输入返回空", ms_login.extract_code("") is None)
    check("窗口标题提取", ms_login._extract_code("登录 " + url) == "M.R3_ABC-1")
    check("普通标题返回空", ms_login._extract_code("Just a title") is None)

    ev = threading.Event()
    ev.set()
    check("取消后立即返回",
          ms_login.get_code_from_browser("http://x", cancel_event=ev,
                                         open_browser=False) is None)


def test_cli_aliases():
    print("[命令短称]")
    from minecraft_launcher.cli import build_parser
    import main as main_entry

    pairs = [("ls", "list", []),
             ("i", "install", ["1.21.1"]),
             ("l", "launch", ["1.21.1"]),
             ("f", "fabric", ["list", "1.21.1"]),
             ("m", "mod", ["search", "jei"]),
             ("j", "java", []),
             ("c", "config", ["show"])]
    ap = build_parser()
    for alias, full, extra in pairs:
        a1 = ap.parse_args([alias] + extra)
        a2 = ap.parse_args([full] + extra)
        check("%s <-> %s 解析一致" % (alias, full),
              a1.command in (alias, full) and a1.func is a2.func,
              (a1.command, a2.command))
    check("入口识别全部短称",
          all(a in main_entry.CLI_COMMANDS for a, _, _ in pairs))
    check("未知短称不会误入", "x" not in main_entry.CLI_COMMANDS)


def test_legacy_args():
    print("[老版本启动参数]")
    mapping = {
        "auth_player_name": "Steve",
        "auth_session": "token:0:uuid",
        "game_directory": "C:/mc dir",
        "game_assets": "C:/mc dir/assets",
    }
    template = "${auth_player_name} ${auth_session} --gameDir ${game_directory} --assetsDir ${game_assets}"
    args = GameLauncher._legacy_args(template, mapping)
    check("会话参数正确", args[1] == "token:0:uuid", args)
    check("assetsDir 带值", args[args.index("--assetsDir") + 1] == "C:/mc dir/assets", args)
    check("带空格的路径没被拆开", "C:/mc dir" in args, args)
    check("没有空参数", "" not in args, args)


def main():
    # 放在仓库根目录下；用 makedirs 而不是 mkdtemp（后者会设成 0700，
    # 在某些受限沙箱里会导致后续写入被拒绝）
    tmp = os.path.join(os.getcwd(), ".tianfun-test-tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    try:
        test_rules()
        test_offline_uuid()
        test_config(tmp)
        test_build_command(tmp)
        test_java_executable(tmp)
        test_download_dedupe()
        test_curseforge()
        test_ms_login()
        test_cli_aliases()
        test_legacy_args()
        test_portable_config(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    for f in FAIL:
        print("  -", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
