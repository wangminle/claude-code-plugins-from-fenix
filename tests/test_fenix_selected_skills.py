"""fenix-selected-skills.sh / .ps1 的本地端到端回归测试。

默认只跑本机 Bash；跨环境回归按需开启：

    FENIX_TEST_DOCKER_BASH=1  # Docker Bash 5（默认镜像 fenix-selected-skills-bash:test）
    FENIX_TEST_DOCKER_PWSH=1  # Docker PowerShell 7.4（默认镜像 fenix-selected-skills-pwsh:test）

两种 Docker 镜像缺少依赖时，测试会用 tests/Dockerfile.bash / tests/Dockerfile.pwsh
自动构建一次；构建失败（例如离线）时整组跳过并给出原因。也可用
FENIX_BASH_IMAGE / FENIX_PWSH_IMAGE 指定已构建好的镜像。
Windows 本机安装 PowerShell 后还会自动运行 NativeWindowsPowerShellSkillsScriptTest。
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
SOURCE = ROOT / "2-claude自选skills列表" / "fenix-selected-skills.sh"
DEFAULT_BASH_IMAGE = "fenix-selected-skills-bash:test"
DEFAULT_PWSH_IMAGE = "fenix-selected-skills-pwsh:test"


def image_has_deps(tag):
    probe = subprocess.run(
        ["docker", "run", "--rm", tag, "sh", "-c",
         "command -v git >/dev/null && command -v jq >/dev/null && command -v curl >/dev/null"],
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


def ensure_docker_image(tag, dockerfile, auto_build=True):
    """确保测试镜像可用且含 git/jq/curl；缺失或残缺时构建，构建不了就跳过整组测试。"""
    try:
        inspect = subprocess.run(
            ["docker", "image", "inspect", tag], capture_output=True, text=True
        )
    except FileNotFoundError:
        raise unittest.SkipTest("未找到 docker 可执行文件")
    if inspect.returncode == 0 and image_has_deps(tag):
        return tag
    if not auto_build:
        raise unittest.SkipTest(f"镜像 {tag} 不存在或缺少 git/jq/curl（FENIX_*_IMAGE 指定后不会自动构建）")
    if os.environ.get("FENIX_NO_DOCKER_BUILD") == "1":
        raise unittest.SkipTest(f"镜像 {tag} 不存在，且设置了 FENIX_NO_DOCKER_BUILD=1")
    build = subprocess.run(
        ["docker", "build", "-t", tag, "-f", str(TESTS_DIR / dockerfile), str(TESTS_DIR)],
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        # 部分网络下 BuildKit 的 DNS 拉不动包管理器镜像，退回宿主网络再试一次
        build = subprocess.run(
            ["docker", "build", "--network", "host", "-t", tag,
             "-f", str(TESTS_DIR / dockerfile), str(TESTS_DIR)],
            capture_output=True,
            text=True,
        )
    if build.returncode != 0:
        detail = (build.stderr or build.stdout or "").strip()[-800:]
        raise unittest.SkipTest(f"无法构建测试镜像 {tag}（离线？）：{detail}")
    return tag


def docker_git_path(image):
    proc = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "sh", image, "-c", "command -v git"],
        capture_output=True, text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise unittest.SkipTest(f"镜像 {image} 内找不到 git")
    return proc.stdout.strip()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SkillsScriptTest(unittest.TestCase):
    native_windows = False
    implementation = "bash"

    def setUp(self):
        if self.__class__ is SkillsScriptTest and (os.name == "nt" or not shutil.which("bash")):
            raise unittest.SkipTest("本机 Bash 场景需要非 Windows 环境；Windows 请运行 PowerShell 测试类")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.remote = self.tmp / "remote"
        self.remote.mkdir()
        self.script = self.tmp / "fenix-selected-skills.sh"
        text = SOURCE.read_text(encoding="utf-8").replace(
            'GITHUB="https://github.com"', f'GITHUB="{self.remote}"'
        )
        self.script.write_text(text, encoding="utf-8")
        self.script.chmod(0o755)
        self.data = self.tmp / "fenix-selected-skills.json"
        self.md = self.tmp / "fenix-selected-skills.md"
        self.target = self.tmp / "skills"
        self.repo, self.version = self.make_repo("demo", "root", "")
        self.write_data(
            [
                {
                    "type": "测试",
                    "name": "root-skill",
                    "repo": "demo/root",
                    "path": "",
                    "version": self.version,
                    "version_kind": "commit",
                    "description": "a | b",
                    "checked_at": "",
                }
            ]
        )

    def run_git(self, *args):
        return subprocess.run(
            ["git", *map(str, args)], check=True, capture_output=True, text=True
        ).stdout.strip()

    def push_current(self, work, bare):
        branch = self.run_git("-C", work, "rev-parse", "--abbrev-ref", "HEAD")
        self.run_git("-C", work, "push", "--quiet", bare, f"HEAD:{branch}")

    def make_repo(self, owner, name, path, tags=()):
        work = self.tmp / f"work-{owner}-{name}"
        skill = work / path if path else work
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: root-skill\ndescription: test\n---\n\n# Test\n",
            encoding="utf-8",
        )
        (skill / "payload.txt").write_text("payload\n", encoding="utf-8")
        self.run_git("init", "--quiet", work)
        self.run_git("-C", work, "config", "user.email", "test@example.com")
        self.run_git("-C", work, "config", "user.name", "Test")
        self.run_git("-C", work, "add", ".")
        self.run_git("-C", work, "commit", "--quiet", "-m", "initial")
        for tag in tags:
            self.run_git("-C", work, "tag", tag)
        bare = self.remote / owner / f"{name}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        self.run_git("clone", "--quiet", "--bare", work, bare)
        version = self.run_git("-C", work, "rev-parse", "HEAD")
        return bare, version

    def write_data(self, skills):
        value = {"schema_version": 1, "updated_at": "2000-01-01", "notes": [], "skills": skills}
        self.data.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def read_data(self):
        return json.loads(self.data.read_text(encoding="utf-8"))

    def base_entry(self, **updates):
        entry = {
            "type": "测试", "name": "root-skill", "repo": "demo/root", "path": "",
            "version": self.version, "version_kind": "commit", "description": "", "checked_at": "",
        }
        entry.update(updates)
        return entry

    def commit_files(self, work, bare, files, message="update"):
        """写入（值为 None 表示删除）文件后提交并推送到 bare 仓库，返回新的提交 SHA。"""
        for rel, content in files.items():
            path = work / rel
            if content is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        self.run_git("-C", work, "add", "-A")
        self.run_git("-C", work, "commit", "--quiet", "-m", message)
        self.push_current(work, bare)
        return self.run_git("-C", work, "rev-parse", "HEAD")

    def run_script(self, *args, env=None, expected=0):
        actual_env = dict(os.environ, HOME=str(self.tmp), NO_COLOR="1")
        if env:
            actual_env.update(env)
        proc = subprocess.run(
            ["bash", str(self.script), *map(str, args)],
            cwd=self.tmp,
            env=actual_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(
            proc.returncode,
            expected,
            f"command: {args}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return proc

    def offline_env(self, code=None):
        bindir = self.tmp / "bin"
        bindir.mkdir(exist_ok=True)
        if self.native_windows:
            curl = bindir / "curl.bat"
            curl.write_text("@echo off\r\n" + (f"echo {code}\r\n" if code else "exit /b 1\r\n"), encoding="utf-8")
            gh = bindir / "gh.bat"
            gh.write_text("@echo off\r\nexit /b 1\r\n", encoding="utf-8")
        else:
            curl = bindir / "curl"
            if code is None:
                curl.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            else:
                curl.write_text(f"#!/bin/sh\nprintf '{code}'\n", encoding="utf-8")
            curl.chmod(0o755)
            gh = bindir / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def remote_md_env(self, source):
        # 旧实现只用 curl 取远端 SKILL.md 做比较；这里让 curl 替身返回指定文件，
        # 以便回归用例能复现「SKILL.md 相同但配套文件不同」的场景（BUG-056）。
        bindir = self.tmp / "bin-remote-md"
        bindir.mkdir(exist_ok=True)
        if self.native_windows:
            curl = bindir / "curl.bat"
            curl.write_text(
                "@echo off\r\nset \"out=\"\r\n:parse\r\n"
                "if \"%~1\"==\"\" goto done\r\n"
                "if \"%~1\"==\"-o\" (\r\n  set \"out=%~2\"\r\n  shift\r\n  shift\r\n  goto parse\r\n)\r\n"
                "shift\r\ngoto parse\r\n:done\r\n"
                "copy /y \"%FIXTURE_SKILL%\" \"%out%\" >nul\r\n",
                encoding="utf-8",
            )
            gh = bindir / "gh.bat"
            gh.write_text("@echo off\r\nexit /b 1\r\n", encoding="utf-8")
        else:
            curl = bindir / "curl"
            curl.write_text(
                "#!/bin/sh\n"
                "out=''\n"
                "while [ $# -gt 0 ]; do\n"
                "  if [ \"$1\" = '-o' ]; then out=\"$2\"; shift 2; else shift; fi\n"
                "done\n"
                "cp \"$FIXTURE_SKILL\" \"$out\"\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)
            gh = bindir / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)
        env = {
            "PATH": str(bindir) + os.pathsep + os.environ.get("PATH", ""),
            "FIXTURE_SKILL": str(source),
        }
        return env

    def git_offline_env(self):
        """让 git 只能 ls-remote、不能 clone/fetch：模拟版本可查但内容无法下载。"""
        env = {"REAL_GIT": shutil.which("git")}
        if self.implementation == "bash":
            bindir = self.tmp / "bin-git-offline"
            bindir.mkdir()
            wrapper = bindir / "git"
            wrapper.write_text(
                '#!/bin/sh\ncase "$*" in *clone*|*fetch*) exit 1;; esac\nexec "$REAL_GIT" "$@"\n',
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            env["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]
        else:
            script = self.script.read_text(encoding="utf-8-sig")
            self.script.write_text(
                "function git {\n"
                "  if ($args -contains 'clone' -or $args -contains 'fetch') { $global:LASTEXITCODE = 1; return }\n"
                "  & $env:REAL_GIT @args\n"
                "}\n" + script,
                encoding="utf-8-sig",
            )
        return env

    def install(self):
        return self.run_script("install", "root-skill", "--target", self.target)

    def test_empty_root_path_and_markdown_pipe(self):
        self.run_script("check")
        listing = self.run_script("list").stdout
        self.assertIn("a \\| b", listing)
        self.install()
        self.assertTrue((self.target / "root-skill" / "SKILL.md").is_file())
        self.assertEqual(self.read_data()["skills"][0]["path"], "")

    def test_sync_dry_run_changes_nothing(self):
        before = digest(self.data)
        self.run_script("sync", "root-skill", "--dry-run", "--target", self.target)
        self.assertEqual(digest(self.data), before)
        self.assertFalse(self.md.exists())
        self.assertFalse(self.target.exists())

    def test_failed_download_preserves_managed_install(self):
        self.install()
        extra = self.target / "root-skill" / "keep.txt"
        extra.write_text("keep\n", encoding="utf-8")
        data = self.read_data()
        data["skills"][0]["path"] = "missing"
        self.write_data(data["skills"])
        self.run_script("install", "root-skill", "--force", "--target", self.target, expected=1)
        self.assertEqual(extra.read_text(encoding="utf-8"), "keep\n")
        self.assertTrue((self.target / "root-skill" / "SKILL.md").is_file())

    def test_unmanaged_sync_requires_force_and_backs_up(self):
        original = self.target / "root-skill"
        original.mkdir(parents=True)
        (original / "SKILL.md").write_text("local\n", encoding="utf-8")
        env = self.offline_env()
        proc = self.run_script("sync", "root-skill", "--target", self.target, env=env)
        self.assertIn("--force", proc.stdout + proc.stderr)
        self.assertEqual((original / "SKILL.md").read_text(encoding="utf-8"), "local\n")
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("未托管", status)
        self.run_script("sync", "root-skill", "--force", "--target", self.target, env=env)
        self.assertIn("name: root-skill", (original / "SKILL.md").read_text(encoding="utf-8"))
        backups = list((self.target / ".backups").glob("root-skill-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "SKILL.md").read_text(encoding="utf-8"), "local\n")

    def test_update_reinstalls_missing_managed_directory(self):
        self.install()
        shutil.rmtree(self.target / "root-skill")
        self.run_script("update", "root-skill", "--target", self.target)
        self.assertTrue((self.target / "root-skill" / "SKILL.md").is_file())

    def test_semver_ignores_prefix_and_prefers_release(self):
        self.run_git("-C", self.repo, "tag", "v1.0.0-alpha.1")
        self.run_git("-C", self.repo, "tag", "v1.0.0")
        self.run_git("-C", self.repo, "tag", "v1.2.0")
        self.run_git("-C", self.repo, "tag", "skill-v4.10.0-beta.1")
        self.run_git("-C", self.repo, "tag", "skill-v4.10.0")
        self.run_script("refresh", "root-skill")
        self.assertEqual(self.read_data()["skills"][0]["version"], "skill-v4.10.0")
        self.run_git("-C", self.repo, "tag", "foo-1.0.0-v5.0.0")
        self.run_git("-C", self.repo, "tag", "v5.0.0-alpha-1+build-x")
        self.run_script("refresh", "root-skill")
        self.assertEqual(self.read_data()["skills"][0]["version"], "foo-1.0.0-v5.0.0")
        long_tag = "v999999999999999999999999.0.0"
        self.run_git("-C", self.repo, "tag", long_tag)
        self.run_script("refresh", "root-skill")
        self.assertEqual(self.read_data()["skills"][0]["version"], long_tag)

    def test_network_http_error_fails_without_success_message(self):
        proc = self.run_script("check", "--network", env=self.offline_env("404"), expected=1)
        output = proc.stdout + proc.stderr
        self.assertIn("HTTP 404", output)
        self.assertNotIn("远端检查通过", output)
        self.assertNotIn("✓ 检查通过", output)

    def test_add_missing_value_and_path_validation(self):
        proc = self.run_script("add", "--name", expected=1)
        self.assertIn("--name 需要参数", proc.stdout + proc.stderr)
        data = self.read_data()
        data["skills"][0]["path"] = "..foo"
        self.write_data(data["skills"])
        self.run_script("check")
        data["skills"][0]["path"] = "..\\escape"
        self.write_data(data["skills"])
        self.run_script("check", expected=1)

    def test_batch_continues_after_unknown_name_but_returns_failure(self):
        self.run_script("install", "unknown", "root-skill", "--target", self.target, expected=1)
        self.assertTrue((self.target / "root-skill" / "SKILL.md").is_file())

    def test_empty_version_keeps_columns_aligned(self):
        data = self.read_data()
        data["skills"][0]["version"] = ""
        data["skills"][0]["version_kind"] = "commit"  # add --no-refresh 的中间态
        self.write_data(data["skills"])

        proc = self.run_script("check", expected=1)
        output = proc.stdout + proc.stderr
        self.assertIn("version 为空", output)
        # 空字段若挤掉后面的列，会误报 version_kind 非法 / path 非法
        self.assertNotIn("version_kind 只能是", output)
        self.assertNotIn("path 必须", output)

        status = self.run_script("status", "--target", self.target).stdout
        self.assertNotIn("commit", status)

        proc = self.run_script(
            "install", "root-skill", "--target", self.target,
            env=self.offline_env(), expected=1,
        )
        self.assertIn("版本为空", proc.stdout + proc.stderr)
        self.assertFalse((self.target / "root-skill").exists())

    def test_empty_type_reported_without_shifting_columns(self):
        data = self.read_data()
        data["skills"][0]["type"] = ""
        data["skills"][0]["description"] = "第一行\n第二行"
        self.write_data(data["skills"])

        proc = self.run_script("check", expected=1)
        output = proc.stdout + proc.stderr
        self.assertIn("type 为空", output)
        self.assertNotIn("version 为空", output)
        self.assertNotIn("path 必须", output)
        self.assertNotIn("version_kind 只能是", output)

    def test_relative_state_file_lands_in_cwd(self):
        env = {"SKILLS_STATE_FILE": "state.json"}
        self.run_script("install", "root-skill", "--target", self.target, env=env)
        state = self.tmp / "state.json"
        self.assertTrue(state.is_file())
        self.assertIn("root-skill", json.loads(state.read_text(encoding="utf-8"))["skills"])

    def test_info_commands_reject_extra_args(self):
        for cmd in ("help", "env", "list", "render"):
            proc = self.run_script(cmd, "extra", expected=1)
            self.assertIn("不接受参数", proc.stdout + proc.stderr)

    def test_path_forms_are_normalized(self):
        _, version = self.make_repo("demo", "nested", "skills/x")
        for path in ("skills/x/", "./skills/x", "skills//x", "skills/x/."):
            self.write_data([
                {
                    "type": "测试",
                    "name": "nested-skill",
                    "repo": "demo/nested",
                    "path": path,
                    "version": version,
                    "version_kind": "commit",
                    "description": "",
                    "checked_at": "",
                }
            ])
            self.run_script("check")
            self.run_script("install", "nested-skill", "--target", self.target)
            self.assertTrue((self.target / "nested-skill" / "SKILL.md").is_file(), path)
            shutil.rmtree(self.target)
        self.run_script(
            "add", "--name", "added", "--type", "测试", "--repo", "demo/nested",
            "--path", "skills/x/", "--no-refresh",
        )
        self.assertEqual(self.read_data()["skills"][-1]["path"], "skills/x")

    def test_control_chars_in_path_fail_check(self):
        data = self.read_data()
        data["skills"][0]["path"] = "skills/\nx"
        self.write_data(data["skills"])
        proc = self.run_script("check", expected=1)
        self.assertIn("path 必须", proc.stdout + proc.stderr)

    def test_malformed_skills_entry_fails_all_commands(self):
        self.write_data(["oops"])
        for args in (("check",), ("status", "--target", self.target)):
            proc = self.run_script(*args, expected=1)
            self.assertIn("结构错误", proc.stdout + proc.stderr)

    def test_non_string_field_types_fail(self):
        data = self.read_data()
        data["skills"][0]["version"] = 1.5
        self.write_data(data["skills"])
        proc = self.run_script("check", expected=1)
        self.assertIn("结构错误", proc.stdout + proc.stderr)

    def test_network_unreachable_api_keeps_raw_http_error(self):
        bindir = self.tmp / "bin-raw-only"
        bindir.mkdir(exist_ok=True)
        if self.native_windows:
            curl = bindir / "curl.bat"
            curl.write_text(
                "@echo off\r\necho %*| find \"api.github.com\" >nul && exit /b 1\r\necho 404\r\n",
                encoding="utf-8",
            )
            gh = bindir / "gh.bat"
            gh.write_text("@echo off\r\nexit /b 1\r\n", encoding="utf-8")
        else:
            curl = bindir / "curl"
            curl.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in\n"
                "  *api.github.com*) exit 1 ;;\n"
                "esac\n"
                "printf '404'\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)
            gh = bindir / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)
        env = {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

        proc = self.run_script("check", "--network", env=env, expected=1)
        output = proc.stdout + proc.stderr
        self.assertIn("HTTP 404", output)
        self.assertNotIn("远端未验证", output)

    def test_network_api_fallback_includes_skill_md_path(self):
        # 防止 PowerShell 双引号里 "$apiPath?ref=$ver" 被当成变量名 $apiPath?ref 吞掉路径
        bindir = self.tmp / "bin-api-url"
        bindir.mkdir(exist_ok=True)
        expected_fragment = f"contents/SKILL.md?ref={self.version}"
        if self.native_windows:
            curl = bindir / "curl.bat"
            curl.write_text(
                f"@echo off\r\necho %*| find \"{expected_fragment}\" >nul && (echo 200 & exit /b 0)\r\necho 000\r\n",
                encoding="utf-8",
            )
            gh = bindir / "gh.bat"
            gh.write_text("@echo off\r\nexit /b 1\r\n", encoding="utf-8")
        else:
            curl = bindir / "curl"
            curl.write_text(
                "#!/bin/sh\n"
                f"case \"$*\" in\n  *{expected_fragment}*) printf '200'; exit 0 ;;\nesac\n"
                "printf '000'\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)
            gh = bindir / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)
        env = {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}
        if self.native_windows:
            script = self.script.read_text(encoding="utf-8-sig")
            boundary = "function Get-CurlCode("
            override = 'if ($env:FENIX_TEST_CURL) { $script:CurlCmd = Get-Command $env:FENIX_TEST_CURL }\n\n'
            if override not in script:
                self.script.write_text(script.replace(boundary, override + boundary, 1), encoding="utf-8-sig")
            env["FENIX_TEST_CURL"] = str(curl)
        proc = self.run_script("check", "--network", env=env)
        self.assertIn("远端检查通过", proc.stdout)

    def test_sync_failure_returns_nonzero_and_restores_entry(self):
        data = self.read_data()
        data["skills"][0]["path"] = "missing"
        self.write_data(data["skills"])
        before_data = self.read_data()
        proc = self.run_script("sync", "root-skill", "--target", self.target, expected=1)
        self.assertIn("缺少 SKILL.md", proc.stdout + proc.stderr)
        self.assertEqual(self.read_data(), before_data)
        self.assertFalse(self.md.exists())
        self.assertFalse((self.target / "root-skill").exists())

    def test_status_compares_full_version_and_kind(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("test\n", encoding="utf-8")
        marker = {
            "repo": "demo/root", "path": "", "version": "3d5508ab",
            "version_kind": "tag", "installed_at": "2026-01-01 00:00",
        }
        (skill / ".skill-manager.json").write_text(json.dumps(marker), encoding="utf-8")
        data = self.read_data()
        data["skills"][0]["version"] = "3d5508abdeadbeef"
        data["skills"][0]["version_kind"] = "commit"
        self.write_data(data["skills"])
        output = self.run_script("status", "--target", self.target).stdout
        self.assertIn("可更新", output)
        self.assertNotIn("已最新", output)

    def test_sparse_checkout_anchors_top_level_directory(self):
        _, _ = self.make_repo("demo", "anchor", "demo", tags=("v1.0.0",))
        data = self.read_data()
        data["skills"][0].update(
            repo="demo/anchor", path="demo", version="v1.0.0", version_kind="tag"
        )
        self.write_data(data["skills"])
        real_git = shutil.which("git")
        log = self.tmp / "git.log"
        if self.native_windows:
            # Windows 下 cmd.exe 的 .bat 包装会吞掉 FETCH_HEAD^{commit} 中的 ^，
            # 改用 PowerShell 函数拦截并原样转发给真实 git.exe。
            script = self.script.read_text(encoding="utf-8-sig")
            self.script.write_text(
                "function git {\n"
                "  Add-Content -LiteralPath $env:GIT_LOG -Value ($args -join ' ') -Encoding UTF8\n"
                "  & $env:REAL_GIT @args\n"
                "}\n" + script,
                encoding="utf-8-sig",
            )
            env = {"GIT_LOG": str(log), "REAL_GIT": str(real_git)}
        else:
            bindir = self.tmp / "bin-git-log"
            bindir.mkdir()
            wrapper = bindir / "git"
            wrapper.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$GIT_LOG\"\n"
                "exec \"$REAL_GIT\" \"$@\"\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            env = {
                "PATH": str(bindir) + os.pathsep + os.environ["PATH"],
                "GIT_LOG": str(log), "REAL_GIT": str(real_git),
            }
        self.run_script("install", "root-skill", "--target", self.target, env=env)
        self.assertIn("sparse-checkout set --no-cone /demo/", log.read_text(encoding="utf-8"))
        self.assertTrue((self.target / "root-skill" / "SKILL.md").is_file())

    def test_sync_dry_run_adoption_is_explicit_and_writes_nothing(self):
        work = self.tmp / "work-demo-root"
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, skill / name)
        before = digest(self.data)
        proc = self.run_script("sync", "root-skill", "--dry-run", "--target", self.target)
        self.assertIn("[dry-run] root-skill：内容与最新版一致，将纳入管理", proc.stdout)
        self.assertEqual(digest(self.data), before)
        self.assertFalse((skill / ".skill-manager.json").exists())
        self.assertFalse((self.target / ".skills-manager.json").exists())

    def test_bom_frontmatter_name_is_checked(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        content = "---\nname: other\ndescription: test\n---\n"
        (skill / "SKILL.md").write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))
        proc = self.run_script(
            "sync", "root-skill", "--dry-run", "--target", self.target,
            env=self.offline_env(),
        )
        self.assertIn("不一致", proc.stdout + proc.stderr)

    def test_sync_accepts_only_declared_frontmatter_name(self):
        entry = self.read_data()["skills"][0]
        self.write_data([
            dict(entry, name="short-name", skill_name="root-skill"),
            dict(entry, name="wrong-name", skill_name="expected-name"),
        ])
        self.run_script("install", "--target", self.target)
        proc = self.run_script("sync", "--dry-run", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertIn("short-name 已是最新", output)
        self.assertNotIn("short-name：", output)
        self.assertIn("wrong-name：", output)
        self.assertIn("不一致", output)

    def test_invalid_skill_name_fails_check(self):
        entry = self.read_data()["skills"][0]
        for bad in ("bad name", "bad\nname", "root-skill\n", "root-\x00skill", "../evil"):
            with self.subTest(skill_name=bad):
                self.write_data([dict(entry, skill_name=bad)])
                proc = self.run_script("check", expected=1)
                self.assertIn("skill_name", proc.stdout + proc.stderr)

    def test_non_directory_sync_message_is_not_contradictory(self):
        self.target.mkdir(parents=True)
        (self.target / "root-skill").write_text("file\n", encoding="utf-8")
        proc = self.run_script("sync", "root-skill", "--dry-run", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertIn("不是目录", output)
        self.assertNotIn("[dry-run] root-skill：将安装", output)

    def test_copy_failure_preserves_old_install_and_restores_sync_entry(self):
        if self.implementation != "bash":
            self.skipTest("仅注入 Bash cp 失败")
        bare, _ = self.make_repo("demo", "copy", "skills/x", tags=("v1.0.0",))
        data = self.read_data()
        data["skills"][0].update(repo="demo/copy", path="skills/x", version="v1.0.0", version_kind="tag")
        self.write_data(data["skills"])
        self.install()
        skill_md = self.target / "root-skill" / "SKILL.md"
        before_content = skill_md.read_bytes()
        before_entry = self.read_data()["skills"][0]
        self.run_git("-C", bare, "tag", "v2.0.0")
        bindir = self.tmp / "bin-cp-fail"
        bindir.mkdir()
        cp = bindir / "cp"
        cp.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        cp.chmod(0o755)
        env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"]}
        self.run_script("install", "root-skill", "--force", "--target", self.target, env=env, expected=1)
        self.assertEqual(skill_md.read_bytes(), before_content)
        self.run_script("sync", "root-skill", "--target", self.target, env=env, expected=1)
        self.assertEqual(skill_md.read_bytes(), before_content)
        self.assertEqual(self.read_data()["skills"][0], before_entry)

    def test_tar_failure_preserves_old_install(self):
        if self.implementation != "bash":
            self.skipTest("仅注入 Bash tar 失败")
        self.install()
        skill_md = self.target / "root-skill" / "SKILL.md"
        before = skill_md.read_bytes()
        bindir = self.tmp / "bin-tar-fail"
        bindir.mkdir()
        tar = bindir / "tar"
        tar.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        tar.chmod(0o755)
        env = {"PATH": str(bindir) + os.pathsep + os.environ["PATH"]}
        self.run_script("install", "root-skill", "--force", "--target", self.target, env=env, expected=1)
        self.assertEqual(skill_md.read_bytes(), before)

    def test_update_failure_returns_nonzero_and_restores_entry(self):
        bare, _ = self.make_repo("demo", "update", "skills/x", tags=("v1.0.0",))
        data = self.read_data()
        data["skills"][0].update(repo="demo/update", path="skills/x", version="v1.0.0", version_kind="tag")
        self.write_data(data["skills"])
        self.install()
        self.run_git("-C", bare, "tag", "v2.0.0")
        data = self.read_data()
        data["skills"][0]["path"] = "missing"
        self.write_data(data["skills"])
        before = self.read_data()["skills"][0]
        self.run_script("update", "root-skill", "--target", self.target, expected=1)
        self.assertEqual(self.read_data()["skills"][0], before)
        marker = json.loads((self.target / "root-skill" / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], "v1.0.0")

    def test_marker_write_failure_restores_update_and_sync_entries(self):
        # BUG-030：暂存标记写入抛异常时，sync/update 也必须回滚名单版本。
        bare, _ = self.make_repo("demo", "marker", "skills/x", tags=("v1.0.0",))
        data = self.read_data()
        data["skills"][0].update(repo="demo/marker", path="skills/x", version="v1.0.0", version_kind="tag")
        self.write_data(data["skills"])
        self.install()
        skill_md = self.target / "root-skill" / "SKILL.md"
        before_md = skill_md.read_bytes()
        before_entry = self.read_data()["skills"][0]
        work = self.tmp / "work-demo-marker"
        marker_dir = work / "skills" / "x" / ".skill-manager.json"
        marker_dir.mkdir(parents=True)
        (marker_dir / "blocked.txt").write_text("x\n", encoding="utf-8")
        self.run_git("-C", work, "add", "-A")
        self.run_git("-C", work, "commit", "--quiet", "-m", "marker dir")
        self.push_current(work, bare)
        self.run_git("-C", bare, "tag", "v2.0.0")

        self.run_script("update", "root-skill", "--target", self.target, expected=1)
        self.assertEqual(self.read_data()["skills"][0], before_entry)
        self.assertEqual(skill_md.read_bytes(), before_md)

        self.run_script("sync", "root-skill", "--target", self.target, expected=1)
        self.assertEqual(self.read_data()["skills"][0], before_entry)
        self.assertEqual(skill_md.read_bytes(), before_md)
        marker = json.loads((self.target / "root-skill" / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], "v1.0.0")

    def test_sync_duplicate_name_failure_restores_entry(self):
        # BUG-036：同名重复传入时，回滚快照不能用第二遍升级后的版本。
        bare, _ = self.make_repo("demo", "dup", "skills/x", tags=("v1.0.0",))
        data = self.read_data()
        data["skills"][0].update(repo="demo/dup", path="skills/x", version="v1.0.0", version_kind="tag")
        self.write_data(data["skills"])
        self.install()
        self.run_git("-C", bare, "tag", "v2.0.0")
        data = self.read_data()
        data["skills"][0]["path"] = "missing"
        self.write_data(data["skills"])
        before = self.read_data()["skills"][0]
        self.run_script("sync", "root-skill", "root-skill", "--target", self.target, expected=1)
        self.assertEqual(self.read_data()["skills"][0], before)

    def test_sync_repairs_skill_md_directory(self):
        # BUG-037：历史安装里 SKILL.md 是目录时，sync 应重装修复而不是抛异常退出。
        self.install()
        skill_md = self.target / "root-skill" / "SKILL.md"
        skill_md.unlink()
        skill_md.mkdir()
        (skill_md / "junk.txt").write_text("junk\n", encoding="utf-8")
        self.run_script("sync", "root-skill", "--target", self.target)
        self.assertTrue(skill_md.is_file())
        self.assertIn("name: root-skill", skill_md.read_text(encoding="utf-8"))

    def fail_install_moves(self, *names):
        env = {}
        if self.implementation == "bash":
            bindir = self.tmp / "bin-failed-move"
            bindir.mkdir()
            stub = bindir / "mv"
            stub.write_text(
                '#!/bin/sh\ncase "$1" in ' + "|".join(f"*/{name}" for name in names)
                + ') exit 1;; esac\nexec /bin/mv "$@"\n',
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]
        else:
            script = self.script.read_text(encoding="utf-8-sig")
            patterns = ",".join(f"'{name}'" for name in names)
            self.script.write_text(
                "function Move-Item {\n"
                "  param([string]$LiteralPath, [string]$Destination)\n"
                f"  if ([IO.Path]::GetFileName($LiteralPath) -in @({patterns})) {{ throw 'move failed' }}\n"
                "  Microsoft.PowerShell.Management\\Move-Item -LiteralPath $LiteralPath -Destination $Destination\n"
                "}\n" + script,
                encoding="utf-8-sig",
            )
        return env

    def assert_failed_rollback_preserves_old_directory(self, fail_replacement):
        self.install()
        target = self.target / "root-skill"
        before = {path.name: path.read_bytes() for path in target.iterdir()}
        original = self.read_data()["skills"][0]
        self.run_git("-C", self.repo, "tag", "v2.0.0")
        env = self.fail_install_moves("staged", "old") if fail_replacement else self.fail_install_moves("old")
        if not fail_replacement:
            blocked = self.tmp / "blocked-state"
            blocked.mkdir()
            env["SKILLS_STATE_FILE"] = str(blocked)
        result = self.run_script("sync", "root-skill", "--target", self.target, env=env, expected=1)
        self.assertFalse(target.exists())
        if not fail_replacement:
            self.assertIn("状态写入失败", result.stdout + result.stderr)
        backups = list(self.target.glob(".install-root-skill*/old"))
        self.assertEqual(len(backups), 1, result.stdout + result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in backups[0].iterdir()}, before)
        self.assertIn(str(backups[0]), result.stdout + result.stderr)
        self.assertEqual(self.read_data()["skills"][0], original)

    def test_failed_install_and_rollback_preserves_old_directory(self):
        self.assert_failed_rollback_preserves_old_directory(fail_replacement=True)

    def test_failed_state_write_and_rollback_preserves_old_directory(self):
        self.assert_failed_rollback_preserves_old_directory(fail_replacement=False)

    def test_adoption_marker_failure_leaves_existing_state_unchanged(self):
        work = self.tmp / "work-demo-root"
        target = self.target / "root-skill"
        marker = target / ".skill-manager.json"
        marker.mkdir(parents=True)
        (marker / "keep").write_bytes(b"keep")
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, target / name)
        state = self.target / ".skills-manager.json"
        before_state = b'{"skills":{"other":{"version":"v1.0.0"}}}\n'
        state.write_bytes(before_state)
        original = self.read_data()["skills"][0]
        self.run_git("-C", self.repo, "tag", "v2.0.0")
        result = self.run_script("sync", "root-skill", "--target", self.target, expected=1)
        self.assertNotIn("纳入管理", result.stdout)
        self.assertEqual(state.read_bytes(), before_state)
        self.assertEqual(self.read_data()["skills"][0], original)
        self.assertEqual((marker / "keep").read_bytes(), b"keep")

    def test_adoption_state_failure_removes_new_marker_and_can_retry(self):
        work = self.tmp / "work-demo-root"
        target = self.target / "root-skill"
        target.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, target / name)
        state = self.target / ".skills-manager.json"
        state.mkdir()
        (state / "keep").write_bytes(b"keep")
        original = self.read_data()["skills"][0]
        self.run_git("-C", self.repo, "tag", "v2.0.0")
        result = self.run_script("sync", "root-skill", "--target", self.target, expected=1)
        marker = target / ".skill-manager.json"
        self.assertNotIn("纳入管理", result.stdout)
        self.assertFalse(marker.exists())
        self.assertEqual(list(state.iterdir()), [state / "keep"])
        self.assertEqual(self.read_data()["skills"][0], original)
        shutil.rmtree(state)
        self.run_script("sync", "root-skill", "--target", self.target)
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8"))["version"], "v2.0.0")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]["version"], "v2.0.0")

    def test_leftover_adoption_marker_does_not_authorize_overwrite(self):
        # BUG-039：收编中途失败留下的 adoption_pending 标记，不能单独授权覆盖本地文件。
        work = self.tmp / "work-demo-root"
        target = self.target / "root-skill"
        target.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, target / name)
        state = self.target / ".skills-manager.json"
        state.mkdir()
        marker = target / ".skill-manager.json"
        env = {}
        if self.implementation == "bash":
            bindir = self.tmp / "bin-marker-remove"
            bindir.mkdir()
            stub = bindir / "rm"
            stub.write_text(
                '#!/bin/sh\ncase "$*" in */.skill-manager.json) exit 1;; esac\nexec /bin/rm "$@"\n',
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]
        else:
            script = self.script.read_text(encoding="utf-8-sig")
            self.script.write_text(
                "function Remove-Item {\n"
                "  [CmdletBinding()] param([string]$LiteralPath, [switch]$Force, [switch]$Recurse)\n"
                "  if ([IO.Path]::GetFileName($LiteralPath) -eq '.skill-manager.json') { throw 'remove failed' }\n"
                "  Microsoft.PowerShell.Management\\Remove-Item @PSBoundParameters\n"
                "}\n" + script,
                encoding="utf-8-sig",
            )
        # 状态写入失败、撤销标记也失败：留下 adoption_pending 标记，本次 sync 失败
        result = self.run_script("sync", "root-skill", "--target", self.target, env=env, expected=1)
        self.assertTrue(marker.is_file(), result.stdout + result.stderr)
        self.assertIs(json.loads(marker.read_text(encoding="utf-8"))["adoption_pending"], True)

        def content():
            return {p.name: p.read_bytes() for p in target.iterdir() if p.name != ".skill-manager.json"}

        # 内容仍与最新版一致：中心记录可写后再次 sync 完成收编，本地文件原样保留；
        # 收编标记随中心记录一起升级为普通安装标记，之后不必每次联网核对
        shutil.rmtree(state)
        before = content()
        self.run_script("sync", "root-skill", "--target", self.target, env=env)
        marker_value = json.loads(marker.read_text(encoding="utf-8"))
        self.assertIsNone(marker_value.get("adoption_pending"))
        self.assertEqual((marker_value["repo"], marker_value["version"]), ("demo/root", self.version))
        self.assertEqual(content(), before)
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]["version"], self.version)

        # 只剩 pending 标记、内容又与最新版不同：不能当作已托管覆盖，必须 --force 且先备份
        local_file = target / "local.txt"
        local_file.write_bytes(b"local")
        state.unlink()
        marker.write_text(json.dumps({
            "repo": "demo/root", "path": "", "version": self.version, "version_kind": "commit",
            "installed_at": "2026-01-01 00:00", "adoption_pending": True,
        }), encoding="utf-8")
        result = self.run_script("sync", "root-skill", "--target", self.target)
        output = result.stdout + result.stderr
        self.assertNotIn("已最新", output)
        self.assertNotIn("纳入管理", output)
        self.assertTrue(local_file.is_file(), "半写的收编标记不能授权覆盖本地文件")
        self.assertEqual(local_file.read_bytes(), b"local")
        self.assertFalse(state.exists())
        self.run_script("sync", "root-skill", "--force", "--target", self.target)
        self.assertFalse(local_file.is_file())
        backups = list((self.target / ".backups").glob("root-skill-*"))
        self.assertEqual((backups[0] / "local.txt").read_bytes(), b"local")
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]["version"], self.version)

    def test_branch_with_same_name_does_not_shadow_tag(self):
        bare, _ = self.make_repo("demo", "ambiguous", "", tags=("v1.0.0",))
        work = self.tmp / "work-demo-ambiguous"
        (work / "payload.txt").write_text("branch-content\n", encoding="utf-8")
        self.run_git("-C", work, "add", ".")
        self.run_git("-C", work, "commit", "--quiet", "-m", "branch content")
        self.run_git("-C", work, "branch", "v1.0.0")
        self.run_git("-C", work, "push", "--quiet", bare, "refs/heads/v1.0.0")
        data = self.read_data()
        data["skills"][0].update(repo="demo/ambiguous", path="", version="v1.0.0", version_kind="tag")
        self.write_data(data["skills"])
        self.install()
        self.assertEqual((self.target / "root-skill" / "payload.txt").read_text(encoding="utf-8"), "payload\n")
        marker = json.loads((self.target / "root-skill" / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version_kind"], "tag")

    def test_source_path_change_reinstalls_in_sync_and_update(self):
        bare, _ = self.make_repo("demo", "source", "first")
        work = self.tmp / "work-demo-source"
        second = work / "second"
        second.mkdir()
        (second / "SKILL.md").write_text("---\nname: root-skill\n---\nsecond\n", encoding="utf-8")
        (second / "payload.txt").write_text("second\n", encoding="utf-8")
        self.run_git("-C", work, "add", ".")
        self.run_git("-C", work, "commit", "--quiet", "-m", "second source")
        self.push_current(work, bare)
        version = self.run_git("-C", work, "rev-parse", "HEAD")
        data = self.read_data()
        data["skills"][0].update(repo="demo/source", path="first", version=version, version_kind="commit")
        self.write_data(data["skills"])
        self.install()
        data["skills"][0]["path"] = "second"
        self.write_data(data["skills"])
        self.run_script("sync", "root-skill", "--target", self.target)
        self.assertEqual((self.target / "root-skill" / "payload.txt").read_text(encoding="utf-8"), "second\n")
        data["skills"][0]["path"] = "first"
        self.write_data(data["skills"])
        self.run_script("update", "root-skill", "--target", self.target)
        self.assertEqual((self.target / "root-skill" / "payload.txt").read_text(encoding="utf-8"), "payload\n")

    def test_skill_md_directory_is_rejected(self):
        bare, _ = self.make_repo("demo", "dir-entry", "")
        work = self.tmp / "work-demo-dir-entry"
        (work / "SKILL.md").unlink()
        (work / "SKILL.md").mkdir()
        (work / "SKILL.md" / "data.txt").write_text("not an entry\n", encoding="utf-8")
        self.run_git("-C", work, "add", "-A")
        self.run_git("-C", work, "commit", "--quiet", "-m", "directory entry")
        self.push_current(work, bare)
        version = self.run_git("-C", work, "rev-parse", "HEAD")
        data = self.read_data()
        data["skills"][0].update(repo="demo/dir-entry", version=version)
        self.write_data(data["skills"])
        self.run_script("install", "root-skill", "--target", self.target, expected=1)
        self.assertFalse((self.target / "root-skill").exists())

    def test_empty_marker_is_not_a_managed_credential(self):
        # BUG-053：空对象或残缺的 .skill-manager.json 不能让 install 无备份覆盖本地文件。
        state = self.target / ".skills-manager.json"
        for marker in (None, {}, {"repo": "demo/root", "path": ""}):
            with self.subTest(marker=marker):
                shutil.rmtree(self.target, ignore_errors=True)
                skill = self.target / "root-skill"
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text("local notes\n", encoding="utf-8")
                (skill / "mine.txt").write_text("mine\n", encoding="utf-8")
                if marker is not None:
                    (skill / ".skill-manager.json").write_text(json.dumps(marker), encoding="utf-8")
                proc = self.run_script("install", "root-skill", "--target", self.target)
                self.assertIn("--force", proc.stdout + proc.stderr)
                self.assertEqual((skill / "SKILL.md").read_text(encoding="utf-8"), "local notes\n")
                self.assertEqual((skill / "mine.txt").read_text(encoding="utf-8"), "mine\n")
                self.assertFalse(state.exists())
                self.assertIn("未托管", self.run_script("status", "--target", self.target).stdout)
                # install --force 可以覆盖，但必须先备份
                self.run_script("install", "root-skill", "--force", "--target", self.target)
                self.assertIn("name: root-skill", (skill / "SKILL.md").read_text(encoding="utf-8"))
                self.assertFalse((skill / "mine.txt").exists())
                backups = list((self.target / ".backups").glob("root-skill-*"))
                self.assertEqual(len(backups), 1)
                self.assertEqual((backups[0] / "mine.txt").read_text(encoding="utf-8"), "mine\n")

    def test_update_does_not_delete_file_that_replaced_registered_directory(self):
        # BUG-054：已登记的技能目录被普通文件占用时，update 不得直接删除该文件。
        self.install()
        skill = self.target / "root-skill"
        shutil.rmtree(skill)
        skill.write_text("important\n", encoding="utf-8")
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("路径冲突", status)
        proc = self.run_script("update", "root-skill", "--target", self.target, expected=1)
        self.assertIn("sync --force", proc.stdout + proc.stderr)
        self.assertEqual(skill.read_text(encoding="utf-8"), "important\n")
        proc = self.run_script("sync", "root-skill", "--dry-run", "--force", "--target", self.target)
        self.assertIn("同名非目录将备份并替换", proc.stdout)
        self.assertEqual(skill.read_text(encoding="utf-8"), "important\n")
        self.run_script("sync", "root-skill", "--force", "--target", self.target)
        self.assertTrue(skill.is_dir())
        self.assertIn("name: root-skill", (skill / "SKILL.md").read_text(encoding="utf-8"))
        backups = [path for path in (self.target / ".backups").glob("root-skill-*") if path.is_file()]
        self.assertEqual([path.read_text(encoding="utf-8") for path in backups], ["important\n"])

    def test_replaced_unmarked_directory_is_protected(self):
        # BUG-054：已登记的技能目录被换成没有安装标记的另一个目录时，不能继续当作已托管。
        self.install()
        skill = self.target / "root-skill"
        shutil.rmtree(skill)
        skill.mkdir()
        (skill / "SKILL.md").write_text("---\nname: something-else\n---\nlocal\n", encoding="utf-8")
        (skill / "mine.txt").write_text("mine\n", encoding="utf-8")
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("待验证", status)
        self.assertNotIn("已最新", status)
        self.run_script("install", "root-skill", "--target", self.target)
        self.assertEqual((skill / "mine.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertFalse((self.target / ".backups").exists())
        proc = self.run_script("update", "root-skill", "--target", self.target, expected=1)
        self.assertIn("sync --force", proc.stdout + proc.stderr)
        self.assertEqual((skill / "mine.txt").read_text(encoding="utf-8"), "mine\n")
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertIn("--force", output)
        self.assertNotIn("已最新", output)
        self.assertEqual((skill / "mine.txt").read_text(encoding="utf-8"), "mine\n")
        self.run_script("sync", "root-skill", "--force", "--target", self.target)
        self.assertIn("name: root-skill", (skill / "SKILL.md").read_text(encoding="utf-8"))
        self.assertFalse((skill / "mine.txt").exists())
        backups = list((self.target / ".backups").glob("root-skill-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "mine.txt").read_text(encoding="utf-8"), "mine\n")

    def test_recorded_directory_without_marker_is_verified_before_replacement(self):
        # 目录内标记丢失但中心记录还在：内容仍是记录所指版本时直接续用，不需要 --force，也不产生备份。
        bare, _ = self.make_repo("demo", "lost", "skills/x", tags=("v1.0.0",))
        work = self.tmp / "work-demo-lost"
        self.write_data([self.base_entry(repo="demo/lost", path="skills/x", version="v1.0.0", version_kind="tag")])
        self.install()
        skill = self.target / "root-skill"
        (skill / ".skill-manager.json").unlink()
        self.commit_files(work, bare, {"skills/x/payload.txt": "payload v2\n"})
        self.run_git("-C", bare, "tag", "v2.0.0")
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertNotIn("--force", output)
        self.assertIn("已安装到", output)
        self.assertIn("v2.0.0", output)
        self.assertFalse((self.target / ".backups").exists())
        self.assertEqual((skill / "payload.txt").read_text(encoding="utf-8"), "payload v2\n")
        marker = json.loads((skill / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], "v2.0.0")
        self.assertEqual(self.read_data()["skills"][0]["version"], "v2.0.0")

    def test_sync_compares_whole_directory_before_adoption(self):
        # BUG-056：只比较 SKILL.md 会把缺少配套文件的旧目录登记成最新版。
        bare, _ = self.make_repo("demo", "partial", "skills/x")
        work = self.tmp / "work-demo-partial"
        v1 = self.commit_files(work, bare, {"skills/x/AGENTS.md": "old agents\n"})
        self.run_git("-C", bare, "tag", "v1.0.0", v1)
        self.commit_files(work, bare, {"skills/x/AGENTS.md": "new agents\n", "skills/x/REFERENCE.md": "reference\n"})
        self.run_git("-C", bare, "tag", "v2.0.0")
        self.write_data([self.base_entry(
            name="partial-skill", skill_name="root-skill", repo="demo/partial", path="skills/x",
            version="v2.0.0", version_kind="tag",
        )])

        def stale_copy(extra=None):
            shutil.rmtree(self.target, ignore_errors=True)
            skill = self.target / "partial-skill"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text((work / "skills/x/SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
            (skill / "AGENTS.md").write_text("old agents\n", encoding="utf-8")
            for name, content in (extra or {}).items():
                (skill / name).write_text(content, encoding="utf-8")
            return skill

        # SKILL.md 与最新版相同，但 AGENTS.md 是旧的、还缺 REFERENCE.md：不能登记成最新版。
        # curl 替身返回与最新版相同的 SKILL.md，旧实现只比较它就会误判为内容一致。
        skill = stale_copy()
        proc = self.run_script(
            "sync", "partial-skill", "--target", self.target,
            env=self.remote_md_env(work / "skills/x/SKILL.md"),
        )
        self.assertNotIn("纳入管理", proc.stdout)
        self.assertNotIn("已最新", proc.stdout)
        self.assertIn("--force", proc.stdout + proc.stderr)
        self.assertFalse((self.target / ".skills-manager.json").exists())
        self.run_script("sync", "partial-skill", "--force", "--target", self.target)
        self.assertEqual((skill / "AGENTS.md").read_text(encoding="utf-8"), "new agents\n")
        self.assertTrue((skill / "REFERENCE.md").is_file())
        marker = json.loads((skill / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], "v2.0.0")

        # 带有自有文件的目录：下次升级前必须先备份，不能无备份丢失
        skill = stale_copy({"mine.txt": "mine\n"})
        self.run_script("sync", "partial-skill", "--force", "--target", self.target)
        self.assertFalse((skill / "mine.txt").exists())
        backups = [path for path in (self.target / ".backups").glob("partial-skill-*") if (path / "mine.txt").exists()]
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "mine.txt").read_text(encoding="utf-8"), "mine\n")

    def test_sync_adopts_identical_directory_ignoring_crlf_and_junk(self):
        # 整个目录与最新版一致时直接纳入管理：换行符差异（Windows autocrlf）与系统/缓存垃圾文件不算差异。
        work = self.tmp / "work-demo-root"
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes((work / "SKILL.md").read_bytes().replace(b"\n", b"\r\n"))
        (skill / "payload.txt").write_bytes((work / "payload.txt").read_bytes())
        (skill / ".DS_Store").write_bytes(b"\x00\x00junk")
        (skill / "__pycache__").mkdir()
        (skill / "__pycache__" / "x.cpython-313.pyc").write_bytes(b"\x00")
        for cache in ("scripts/.pytest_cache/CACHEDIR.TAG", "scripts/.ruff_cache/0.15.22/blob"):
            path = skill / cache
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\x00cache")
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        self.assertIn("纳入管理", proc.stdout)
        self.assertFalse((self.target / ".backups").exists())
        self.assertTrue((skill / "__pycache__" / "x.cpython-313.pyc").is_file())
        self.assertTrue((skill / "scripts" / ".ruff_cache" / "0.15.22" / "blob").is_file())
        state = self.target / ".skills-manager.json"
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]["version"], self.version)
        # 内容真有差异（多一个非垃圾文件）时仍然保护
        shutil.rmtree(self.target)
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, skill / name)
        (skill / "notes.txt").write_text("mine\n", encoding="utf-8")
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        self.assertNotIn("纳入管理", proc.stdout)
        self.assertEqual((skill / "notes.txt").read_text(encoding="utf-8"), "mine\n")

    def test_corrupted_state_file_is_preserved(self):
        # BUG-055：中心状态文件损坏时不能当成首次安装覆盖重建。
        self.target.mkdir(parents=True)
        state = self.target / ".skills-manager.json"
        broken = b'{"skills":{"other":{"repo":"a/b","version":"v1.0.0"'
        state.write_bytes(broken)
        proc = self.run_script("install", "root-skill", "--target", self.target, expected=1)
        self.assertIn(str(state), proc.stdout + proc.stderr)
        self.assertEqual(state.read_bytes(), broken)
        self.assertFalse((self.target / "root-skill").exists())
        self.assertEqual(list(self.target.glob(".install-*")), [])
        proc = self.run_script("sync", "root-skill", "--target", self.target, expected=1)
        self.assertEqual(state.read_bytes(), broken)
        proc = self.run_script("update", "--target", self.target, expected=1)
        self.assertIn(str(state), proc.stdout + proc.stderr)
        self.assertEqual(state.read_bytes(), broken)
        # 只读命令仍可运行
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("未安装", status)

    def test_default_update_skips_records_outside_list(self):
        # BUG-057：中心记录含名单外条目时，无参数 update 不应持续返回失败。
        _, nested_version = self.make_repo("demo", "nested", "skills/x")
        self.write_data([
            self.base_entry(),
            self.base_entry(name="nested-skill", repo="demo/nested", path="skills/x", version=nested_version),
        ])
        self.run_script("install", "--target", self.target)
        state = self.target / ".skills-manager.json"
        self.assertEqual(
            sorted(json.loads(state.read_text(encoding="utf-8"))["skills"]), ["nested-skill", "root-skill"]
        )
        nested_md = (self.target / "nested-skill" / "SKILL.md").read_bytes()
        self.run_script("remove", "nested-skill")
        proc = self.run_script("update", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertIn("root-skill 已是最新", output)
        self.assertIn("nested-skill", output)
        self.assertIn("不在名单中", output)
        self.assertNotIn("失败", output)
        self.assertEqual((self.target / "nested-skill" / "SKILL.md").read_bytes(), nested_md)
        self.assertEqual(
            sorted(json.loads(state.read_text(encoding="utf-8"))["skills"]), ["nested-skill", "root-skill"]
        )
        # 显式传入名单外的名称仍然报错
        proc = self.run_script("update", "nested-skill", "--target", self.target, expected=1)
        self.assertIn("不在名单中", proc.stdout + proc.stderr)

    def test_missing_skill_md_is_reported_and_reinstalled(self):
        # BUG-058：缺失 SKILL.md 的同版本目录不能被判为已最新。
        self.install()
        skill_md = self.target / "root-skill" / "SKILL.md"
        skill_md.unlink()
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("入口损坏", status)
        self.assertNotIn("已最新", status)
        proc = self.run_script("update", "root-skill", "--target", self.target)
        self.assertNotIn("已是最新", proc.stdout)
        self.assertTrue(skill_md.is_file())
        self.assertIn("已最新", self.run_script("status", "--target", self.target).stdout)
        # SKILL.md 是目录时同样按入口损坏处理
        skill_md.unlink()
        skill_md.mkdir()
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("入口损坏", status)

    def test_status_reports_source_change(self):
        # BUG-058：只改名单 path 时，status 不能报已最新。
        bare, _ = self.make_repo("demo", "source", "first")
        work = self.tmp / "work-demo-source"
        version = self.commit_files(work, bare, {
            "second/SKILL.md": "---\nname: root-skill\n---\nsecond\n",
            "second/payload.txt": "second\n",
        })
        self.write_data([self.base_entry(repo="demo/source", path="first", version=version)])
        self.install()
        self.assertIn("已最新", self.run_script("status", "--target", self.target).stdout)
        data = self.read_data()
        data["skills"][0]["path"] = "second"
        self.write_data(data["skills"])
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("来源变化", status)
        self.assertNotIn("已最新", status)

    def test_sync_restores_central_record_from_install_marker(self):
        # BUG-059：中心记录丢失但安装标记有效时，sync 应在确认内容后补回记录，默认 update 也不漏项。
        self.install()
        state = self.target / ".skills-manager.json"
        skill = self.target / "root-skill"
        state.unlink()
        proc = self.run_script("sync", "root-skill", "--dry-run", "--target", self.target)
        self.assertIn("将补回中心记录", proc.stdout)
        self.assertFalse(state.exists())
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        self.assertIn("补回中心记录", proc.stdout)
        record = json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]
        self.assertEqual((record["repo"], record["version"]), ("demo/root", self.version))
        proc = self.run_script("update", "--target", self.target)
        self.assertIn("root-skill 已是最新", proc.stdout)

        # 本地内容已与标记版本不一致：不补回记录，也不覆盖；--force 才备份重装
        state.unlink()
        (skill / "mine.txt").write_text("mine\n", encoding="utf-8")
        proc = self.run_script("sync", "root-skill", "--target", self.target)
        output = proc.stdout + proc.stderr
        self.assertNotIn("已补回中心记录", output)
        self.assertNotIn("已最新", output)
        self.assertFalse(state.exists())
        self.assertEqual((skill / "mine.txt").read_text(encoding="utf-8"), "mine\n")
        self.run_script("sync", "root-skill", "--force", "--target", self.target)
        self.assertFalse((skill / "mine.txt").exists())
        backups = list((self.target / ".backups").glob("root-skill-*"))
        self.assertEqual((backups[0] / "mine.txt").read_text(encoding="utf-8"), "mine\n")
        record = json.loads(state.read_text(encoding="utf-8"))["skills"]["root-skill"]
        self.assertEqual(record["version"], self.version)

    def test_pending_adoption_marker_is_verified_and_upgraded(self):
        # 历史上被收编的目录只有 adoption_pending 标记和中心记录。目录内容（忽略缓存目录）仍是记录所指版本时，
        # status 显示待验证；update 核对后补写普通安装标记并报已最新，不产生备份，也不动本地文件。
        self.install()
        skill = self.target / "root-skill"
        marker_path = skill / ".skill-manager.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["adoption_pending"] = True
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
        caches = [skill / "scripts" / ".pytest_cache" / "CACHEDIR.TAG", skill / "scripts" / ".ruff_cache" / "0.15" / "blob"]
        for path in caches:
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\x00cache")
        self.assertIn("待验证", self.run_script("status", "--target", self.target).stdout)
        proc = self.run_script("update", "root-skill", "--target", self.target)
        self.assertIn("root-skill 已是最新", proc.stdout)
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        self.assertIsNone(marker.get("adoption_pending"))
        self.assertEqual(marker["version"], self.version)
        self.assertFalse((self.target / ".backups").exists())
        for path in caches:
            self.assertTrue(path.is_file())
        self.assertIn("已最新", self.run_script("status", "--target", self.target).stdout)

    def test_unverifiable_directory_is_skipped_by_sync_and_fails_update(self):
        # 目录内标记丢失、内容又无法联网核对：sync 保护性跳过并成功返回，update 明确失败并提示重试。
        self.install()
        skill = self.target / "root-skill"
        (skill / ".skill-manager.json").unlink()
        (skill / "mine.txt").write_text("mine\n", encoding="utf-8")
        self.run_git("-C", self.repo, "tag", "v2.0.0")
        env = self.git_offline_env()
        proc = self.run_script("sync", "root-skill", "--target", self.target, env=env)
        self.assertIn("无法获取远端内容校验", proc.stdout + proc.stderr)
        self.assertTrue((skill / "mine.txt").is_file())
        proc = self.run_script("update", "root-skill", "--target", self.target, env=env, expected=1)
        self.assertIn("无法联网校验", proc.stdout + proc.stderr)
        self.assertTrue((skill / "mine.txt").is_file())
        self.assertIn("待验证", self.run_script("status", "--target", self.target).stdout)


    def test_bug060_orphan_marker_requires_verification_before_upgrade(self):
        self.install()
        skill = self.target / "root-skill"
        state = self.target / ".skills-manager.json"
        state.unlink()
        (skill / "mine.txt").write_bytes(b"local")
        work = self.tmp / "work-demo-root"
        self.commit_files(work, self.repo, {"payload.txt": "v2\n"})
        self.run_script("update", "--target", self.target, expected=1)
        self.assertFalse(state.exists())
        self.assertEqual((skill / "mine.txt").read_bytes(), b"local")
        self.run_script("sync", "--force", "--target", self.target)
        backup, = (self.target / ".backups").glob("root-skill-*")
        self.assertEqual((backup / "mine.txt").read_bytes(), b"local")
        self.assertEqual((skill / "payload.txt").read_bytes(), b"v2\n")

    def test_bug061_malformed_marker_cannot_authorize_install(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        (skill / "mine.txt").write_bytes(b"local")
        (skill / ".skill-manager.json").write_text(json.dumps({
            "repo": "missing-owner", "path": "", "version": "?", "version_kind": "invalid"
        }), encoding="utf-8")
        self.install()
        self.assertEqual((skill / "mine.txt").read_bytes(), b"local")
        self.assertFalse((self.target / ".skills-manager.json").exists())

    def test_bug062_restored_old_directory_conflicts_with_central_record(self):
        self.install()
        skill = self.target / "root-skill"
        old = self.tmp / "old"
        shutil.copytree(skill, old)
        version = self.commit_files(self.tmp / "work-demo-root", self.repo, {"payload.txt": "v2\n"})
        self.run_script("update", "--target", self.target)
        shutil.rmtree(skill)
        shutil.copytree(old, skill)
        status = self.run_script("status", "--target", self.target).stdout
        self.assertIn("记录冲突", status)
        self.run_script("update", "--target", self.target)
        self.assertEqual((skill / "payload.txt").read_bytes(), b"v2\n")
        marker = json.loads((skill / ".skill-manager.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], version)

    def test_bug063_binary_files_cannot_match_by_stripping_cr(self):
        work = self.tmp / "work-demo-root"
        (work / "data.bin").write_bytes(b"value\x00\r\n")
        self.run_git("-C", work, "add", "data.bin")
        self.run_git("-C", work, "commit", "-qm", "binary")
        self.push_current(work, self.repo)
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, skill / name)
        (skill / "data.bin").write_bytes(b"value\x00\n")
        self.run_script("sync", "--target", self.target)
        self.assertFalse((skill / ".skill-manager.json").exists())
        self.assertEqual((skill / "data.bin").read_bytes(), b"value\x00\n")

    def test_bug064_managed_upgrade_dry_run_succeeds(self):
        self.install()
        self.commit_files(self.tmp / "work-demo-root", self.repo, {"payload.txt": "v2\n"})
        before = digest(self.data)
        proc = self.run_script("sync", "--dry-run", "--target", self.target)
        self.assertIn("将重新安装", proc.stdout)
        self.assertEqual(digest(self.data), before)

    def test_bug065_directory_comparison_supports_relative_target(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(self.tmp / "work-demo-root" / name, skill / name)
        proc = self.run_script("sync", "--dry-run", "--target", self.target.name)
        self.assertIn("将纳入管理", proc.stdout)

    def test_bug066_explicit_update_does_not_adopt_unregistered_copy(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(self.tmp / "work-demo-root" / name, skill / name)
        before = digest(self.data)
        self.run_script("update", "root-skill", "--target", self.target)
        self.assertFalse((skill / ".skill-manager.json").exists())
        self.assertEqual(digest(self.data), before)

    def test_bug067_multiple_json_roots_are_never_overwritten(self):
        self.target.mkdir()
        state = self.target / ".skills-manager.json"
        broken = b'{"skills":{}}\n{"skills":{"other":{"repo":"a/b"}}}\n'
        state.write_bytes(broken)
        self.run_script("install", "--target", self.target, expected=1)
        self.assertEqual(state.read_bytes(), broken)
        self.assertFalse((self.target / "root-skill").exists())

    def test_bug068_sync_does_not_adopt_through_directory_link(self):
        external = self.tmp / "external"
        external.mkdir()
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(self.tmp / "work-demo-root" / name, external / name)
        self.target.mkdir()
        skill = self.target / "root-skill"
        try:
            skill.symlink_to(external, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"无法创建符号链接：{exc}")
        self.run_script("sync", "--target", self.target)
        self.assertFalse((external / ".skill-manager.json").exists())
        self.run_script("sync", "--force", "--target", self.target)
        backup, = (self.target / ".backups").glob("root-skill-*")
        self.assertTrue(backup.is_symlink())
        self.assertFalse(skill.is_symlink())
        self.assertFalse((external / ".skill-manager.json").exists())

    def test_bug069_git_path_comparison_is_case_sensitive(self):
        _, version = self.make_repo("demo", "case", "first")
        entry = self.base_entry(repo="demo/case", path="first", version=version)
        self.write_data([entry])
        self.install()
        self.write_data([dict(entry, path="FIRST")])
        self.assertIn("来源变化", self.run_script("status", "--target", self.target).stdout)
        self.assertIn("来源变化", self.run_script("sync", "--dry-run", "--target", self.target).stdout)

    def test_bug070_force_backs_up_reserved_marker_even_when_payload_matches(self):
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(self.tmp / "work-demo-root" / name, skill / name)
        marker = skill / ".skill-manager.json"
        marker.write_bytes(b"{}")
        proc = self.run_script("sync", "--dry-run", "--force", "--target", self.target)
        self.assertIn("将备份并更新", proc.stdout)
        self.assertEqual(marker.read_bytes(), b"{}")
        self.run_script("sync", "--force", "--target", self.target)
        backup, = (self.target / ".backups").glob("root-skill-*")
        self.assertEqual((backup / marker.name).read_bytes(), b"{}")


    def test_bug060_orphan_marker_protects_local_files_when_entry_is_missing(self):
        self.install()
        skill = self.target / "root-skill"
        (self.target / ".skills-manager.json").unlink()
        (skill / "SKILL.md").unlink()
        (skill / "mine.txt").write_bytes(b"local")
        self.run_script("update", "--target", self.target, expected=1)
        self.assertEqual((skill / "mine.txt").read_bytes(), b"local")
        self.assertFalse((self.target / ".backups").exists())

    def test_bug063_directory_comparison_checks_link_targets(self):
        work = self.tmp / "work-demo-root"
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        try:
            (work / "link").symlink_to("payload.txt")
            (skill / "link").symlink_to("SKILL.md")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"无法创建符号链接：{exc}")
        self.run_git("-C", work, "add", "link")
        self.run_git("-C", work, "commit", "-qm", "link")
        self.push_current(work, self.repo)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, skill / name)
        self.run_script("sync", "--target", self.target)
        self.assertFalse((skill / ".skill-manager.json").exists())
        (skill / "link").unlink()
        (skill / "link").symlink_to("payload.txt")
        self.run_script("sync", "--target", self.target)
        self.assertTrue((skill / ".skill-manager.json").is_file())

    @unittest.skipIf(os.name == "nt", "Windows 文件权限不使用 Unix 执行位")
    def test_bug063_directory_comparison_checks_executable_mode(self):
        work = self.tmp / "work-demo-root"
        skill = self.target / "root-skill"
        skill.mkdir(parents=True)
        executable = work / "payload.txt"
        executable.chmod(0o755)
        self.run_git("-C", work, "update-index", "--chmod=+x", "payload.txt")
        self.run_git("-C", work, "commit", "-qm", "executable")
        self.push_current(work, self.repo)
        for name in ("SKILL.md", "payload.txt"):
            shutil.copyfile(work / name, skill / name)
        self.run_script("sync", "--target", self.target)
        self.assertFalse((skill / ".skill-manager.json").exists())


@unittest.skipUnless(
    os.environ.get("FENIX_TEST_DOCKER_BASH") == "1",
    "设置 FENIX_TEST_DOCKER_BASH=1 后在 Docker Bash 5 中运行同一组场景"
    "（镜像缺失时按 tests/Dockerfile.bash 自动构建）",
)
class DockerBashSkillsScriptTest(SkillsScriptTest):
    @classmethod
    def setUpClass(cls):
        custom = os.environ.get("FENIX_BASH_IMAGE")
        cls.image = ensure_docker_image(
            custom or DEFAULT_BASH_IMAGE, "Dockerfile.bash", auto_build=not custom
        )
        cls.git_path = docker_git_path(cls.image)

    def run_script(self, *args, env=None, expected=0):
        command = [
            "docker", "run", "--rm", "--network", "none",
            "-e", f"HOME={self.tmp}", "-w", str(self.tmp),
            "-v", f"{self.tmp}:{self.tmp}",
        ]
        for key, value in (env or {}).items():
            if key == "PATH":
                stub = value.split(os.pathsep)[0]
                command += ["-e", f"PATH={stub}:/usr/local/bin:/usr/bin:/bin"]
            elif key == "REAL_GIT":
                command += ["-e", f"REAL_GIT={self.git_path}"]
            else:
                command += ["-e", f"{key}={value}"]
        command += [self.image, "bash", str(self.script)]
        command += list(map(str, args))
        proc = subprocess.run(
            command,
            cwd=self.tmp,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(
            proc.returncode,
            expected,
            f"command: {args}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return proc


@unittest.skipUnless(
    os.environ.get("FENIX_TEST_DOCKER_PWSH") == "1",
    "设置 FENIX_TEST_DOCKER_PWSH=1 后在 Docker PowerShell 中运行同一组场景"
    "（镜像缺失时按 tests/Dockerfile.pwsh 自动构建）",
)
class PowerShellSkillsScriptTest(SkillsScriptTest):
    implementation = "powershell"
    @classmethod
    def setUpClass(cls):
        custom = os.environ.get("FENIX_PWSH_IMAGE")
        cls.image = ensure_docker_image(
            custom or DEFAULT_PWSH_IMAGE, "Dockerfile.pwsh", auto_build=not custom
        )
        cls.git_path = docker_git_path(cls.image)

    def setUp(self):
        super().setUp()
        source = SOURCE.with_suffix(".ps1").read_text(encoding="utf-8-sig")
        source = source.replace("$GitHub = 'https://github.com'", f"$GitHub = '{self.remote}'")
        self.script = self.tmp / "fenix-selected-skills.ps1"
        self.script.write_text(source, encoding="utf-8-sig")

    def run_script(self, *args, env=None, expected=0):
        command = [
            "docker", "run", "--rm", "--network", "none",
            "-e", "OS=Windows_NT", "-e", f"HOME={self.tmp}",
            "-w", str(self.tmp), "-v", f"{self.tmp}:{self.tmp}",
        ]
        for key, value in (env or {}).items():
            if key == "PATH":
                stub = value.split(os.pathsep)[0]
                command += ["-e", f"PATH={stub}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]
            elif key == "REAL_GIT":
                command += ["-e", f"REAL_GIT={self.git_path}"]
            else:
                command += ["-e", f"{key}={value}"]
        command += [self.image, "pwsh", "-NoProfile", "-File", str(self.script)]
        command += list(map(str, args))
        proc = subprocess.run(
            command,
            cwd=self.tmp,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(
            proc.returncode,
            expected,
            f"command: {args}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return proc


@unittest.skipUnless(
    os.environ.get("FENIX_TEST_DOCKER_PWSH") == "1" and os.name != "nt",
    "设置 FENIX_TEST_DOCKER_PWSH=1 后验证 Git Bash 到 PowerShell 的转交",
)
class GitBashPowerShellHandoffTest(unittest.TestCase):
    def test_unicode_script_and_target_survive_native_argument_boundary(self):
        image = ensure_docker_image(
            os.environ.get("FENIX_PWSH_IMAGE", DEFAULT_PWSH_IMAGE),
            "Dockerfile.pwsh", auto_build="FENIX_PWSH_IMAGE" not in os.environ,
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            stubs = {
                "uname": "printf '%s\\n' MINGW64_NT-10.0",
                "cygpath": '''
for path; do :; done
case "$path" in /c/*) path=${path#/c} ;; esac
printf '%s\\n' "$path"
''',
                "pwsh.exe": '''
export LC_ALL=C
case "$*" in
  *[![:print:]]*) printf '%s\\n' 'native argument lost Unicode' >&2; exit 64 ;;
esac
exec pwsh "$@"
''',
            }
            for name, body in stubs.items():
                stub = bindir / name
                stub.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
                stub.chmod(0o755)

            script_dir = root / "安装器's 中文"
            script_dir.mkdir()
            for name in (SOURCE.name, SOURCE.with_suffix(".ps1").name, SOURCE.with_suffix(".json").name):
                shutil.copyfile(SOURCE.with_name(name), script_dir / name)
            target = str(root / "目标's & $变量")
            command = [
                "docker", "run", "--rm", "--network", "none",
                "-e", "OS=Windows_NT", "-e", "LC_ALL=C",
                "-e", f"PATH={bindir}:/usr/local/bin:/usr/bin:/bin",
                "-v", f"{root}:{root}", image, "bash", str(script_dir / SOURCE.name),
            ]
            for args in [(), ("--target", "/c" + target), ("--target=/c" + target,)]:
                with self.subTest(args=args):
                    proc = subprocess.run(
                        [*command, "status", *args], capture_output=True,
                        text=True, encoding="utf-8", timeout=30,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    if args:
                        self.assertIn(f"目标目录：{target}", proc.stdout)
                    self.assertIn("未安装", proc.stdout)

            (bindir / "pwsh.exe").rename(bindir / "powershell.exe")
            proc = subprocess.run(
                [*command, "status", "--未知"], capture_output=True,
                text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("未知参数：--未知", proc.stdout)

            # 验证 -Command 包装精确透传非零退出码（避免 Windows PS 5.1 吞退出码）。
            exit2_script = script_dir / "fenix-selected-skills.ps1"
            orig_ps1 = exit2_script.read_bytes()
            exit2_script.write_text("exit 2\n", encoding="utf-8-sig")
            proc = subprocess.run(
                [*command, "status"], capture_output=True,
                text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            exit2_script.write_bytes(orig_ps1)

            # 无 cygpath 时必须回退 -File（并禁用 MSYS2_ARG_CONV_EXCL=*）以保留 MSYS 原生路径转换。
            (bindir / "cygpath").unlink()
            ascii_dir = root / "ascii-dir"
            ascii_dir.mkdir()
            for name in (SOURCE.name, SOURCE.with_suffix(".ps1").name, SOURCE.with_suffix(".json").name):
                shutil.copyfile(SOURCE.with_name(name), ascii_dir / name)
            ps_stub = bindir / "powershell.exe"
            ps_stub.write_text(
                "#!/bin/sh\n"
                'if [ "${MSYS2_ARG_CONV_EXCL:-}" = "*" ]; then echo "unexpected MSYS2_ARG_CONV_EXCL" >&2; exit 91; fi\n'
                'case " $* " in *" -File "*) ;; *) echo "expected -File fallback: $*" >&2; exit 92 ;; esac\n'
                'exec pwsh "$@"\n',
                encoding="utf-8",
            )
            ps_stub.chmod(0o755)
            ascii_cmd = command[:-1] + [str(ascii_dir / SOURCE.name)]
            proc = subprocess.run(
                [*ascii_cmd, "status"], capture_output=True,
                text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("未安装", proc.stdout)


@unittest.skipUnless(
    os.name == "nt" and (shutil.which("pwsh") or shutil.which("powershell")),
    "仅在 Windows 本机 PowerShell 中运行",
)
class NativeWindowsPowerShellSkillsScriptTest(SkillsScriptTest):
    native_windows = True
    implementation = "powershell"

    @classmethod
    def setUpClass(cls):
        cls.executable = shutil.which("pwsh") or shutil.which("powershell")

    def setUp(self):
        super().setUp()
        source = SOURCE.with_suffix(".ps1").read_text(encoding="utf-8-sig")
        source = source.replace("$GitHub = 'https://github.com'", f"$GitHub = '{self.remote}'")
        self.script = self.tmp / "fenix-selected-skills.ps1"
        self.script.write_text(source, encoding="utf-8-sig")

    def run_script(self, *args, env=None, expected=0):
        actual_env = dict(os.environ, HOME=str(self.tmp), NO_COLOR="1")
        actual_env.update(env or {})
        proc = subprocess.run(
            [
                self.executable, "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(self.script), *map(str, args),
            ],
            cwd=self.tmp,
            env=actual_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(
            proc.returncode,
            expected,
            f"command: {args}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )
        return proc


if __name__ == "__main__":
    unittest.main()
