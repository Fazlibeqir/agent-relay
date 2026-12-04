"""App self-update (appupdate.py) and the Launch card's services (services.py). Nothing here touches the network, Docker, or this computer's real app folders."""
import hashlib
import io
import json
import os
import pathlib
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import about  # noqa: E402
import appapi  # noqa: E402
import appupdate  # noqa: E402
import server  # noqa: E402
import services  # noqa: E402

TAG = "v0.9.0"
GOOD = appupdate.DOWNLOAD_PREFIX + TAG + "/"


def release(tag=TAG, prefix=None):
    prefix = prefix or appupdate.DOWNLOAD_PREFIX + tag + "/"
    names = {"AgentRelay-windows-x64.zip", "AgentRelay-linux-x86_64.tar.gz", "SHA256SUMS.txt"}
    return {"tag_name": tag, "html_url": "https://github.com/Fazlibeqir/agent-relay/releases/tag/" + tag,
            "assets": [{"name": n, "browser_download_url": prefix + n} for n in sorted(names)]}


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        for patcher in (patch.object(appapi, "APPDATA", self.root / "cfg"), patch.object(appupdate, "UPDATES", self.root / "cfg" / "updates"),
                        patch.object(about, "version", lambda: "0.8.0"), patch.dict(appupdate.STATE, {"state": "idle", "checkedAt": 0.0, "latest": "", "url": "", "assetUrl": "", "sumsUrl": "", "progress": 0, "error": ""})):
            patcher.start(); self.addCleanup(patcher.stop)


class Versions(unittest.TestCase):
    def test_a_newer_release_is_newer_and_an_unreadable_version_never_is(self):
        self.assertTrue(appupdate.is_newer("0.3.29", "0.3.28"))
        self.assertTrue(appupdate.is_newer("v0.10.0", "0.9.9"))
        self.assertFalse(appupdate.is_newer("0.3.28", "0.3.28"))
        self.assertFalse(appupdate.is_newer("0.3.27", "0.3.28"))
        self.assertFalse(appupdate.is_newer("0.3.29", "dev"))
        self.assertFalse(appupdate.is_newer("garbage", "0.3.28"))

    def test_a_source_checkout_cannot_update_itself_and_says_why(self):
        self.assertFalse(appupdate.supported())
        s = appupdate.status()
        self.assertFalse(s["supported"])
        self.assertIn("git pull", s["note"])
        self.assertFalse(appupdate.check(force=True)["newer"])

    def test_the_checksum_line_is_found_by_exact_file_name(self):
        text = ("a" * 64 + "  AgentRelay-linux-x86_64.tar.gz\n" + "b" * 64 + " *AgentRelay-windows-x64.zip\n" + "c" * 64 + "  other-AgentRelay-windows-x64.zip\n")
        self.assertEqual(appupdate._expected_hash(text, "AgentRelay-windows-x64.zip"), "b" * 64)
        self.assertEqual(appupdate._expected_hash(text, "missing.zip"), "")


class Settings(Isolated):
    def test_auto_is_the_default_and_only_the_three_modes_are_accepted(self):
        self.assertEqual(appupdate.mode(), "auto")
        for value in ("ask", "off", "auto"):
            appupdate.set_mode(value); self.assertEqual(appupdate.mode(), value)
        with self.assertRaises(ValueError): appupdate.set_mode("always restart")
        self.assertEqual(appupdate.mode(), "auto")

    def test_a_hand_edited_bad_mode_falls_back_to_auto(self):
        appapi.save_config({"updateMode": "yolo"})
        self.assertEqual(appupdate.mode(), "auto")


class Checking(Isolated):
    def setUp(self):
        super().setUp()
        for patcher in (patch.object(appupdate, "supported", lambda: True), patch.object(appupdate.sys, "platform", "win32")):
            patcher.start(); self.addCleanup(patcher.stop)

    def test_only_this_projects_release_files_for_that_tag_are_accepted(self):
        self.assertIsNotNone(appupdate._asset_urls(release()))
        self.assertIsNone(appupdate._asset_urls(release(prefix="https://evil.example/releases/download/v0.9.0/")))
        self.assertIsNone(appupdate._asset_urls(release(prefix=appupdate.DOWNLOAD_PREFIX + "v0.1.0/")))     # a link into another tag
        self.assertIsNone(appupdate._asset_urls({"tag_name": TAG, "assets": []}))

    def test_ask_mode_notices_a_newer_release_and_downloads_nothing(self):
        appupdate.set_mode("ask")
        with patch.object(appupdate, "_get_json", return_value=release()), patch.object(appupdate, "download") as dl:
            s = appupdate.check(force=True)
        self.assertTrue(s["newer"]); self.assertEqual(s["latest"], "0.9.0"); self.assertEqual(s["ready"], "")
        dl.assert_not_called()

    def test_auto_mode_starts_the_download_for_a_newer_release_but_not_for_the_same_one(self):
        with patch.object(appupdate, "_get_json", return_value=release()), patch.object(appupdate, "download") as dl:
            appupdate.check(force=True)
        dl.assert_called_once()
        with patch.object(about, "version", lambda: "0.9.0"), patch.object(appupdate, "_get_json", return_value=release()), patch.object(appupdate, "download") as dl:
            self.assertFalse(appupdate.check(force=True)["newer"])
        dl.assert_not_called()

    def test_off_mode_does_not_ask_github_unless_you_press_check_now(self):
        appupdate.set_mode("off")
        with patch.object(appupdate, "_get_json", return_value=release()) as get:
            appupdate.check(); get.assert_not_called()
            appupdate.check(force=True); get.assert_called_once()

    def test_a_failed_check_is_reported_and_never_raises(self):
        with patch.object(appupdate, "_get_json", side_effect=OSError("offline")):
            s = appupdate.check(force=True)
        self.assertIn("Could not check", s["error"]); self.assertFalse(s["newer"])

    def test_a_check_made_a_moment_ago_is_not_repeated(self):
        with patch.object(appupdate, "_get_json", return_value=release()) as get, patch.object(appupdate, "download"):
            appupdate.check(); appupdate.check()
        self.assertEqual(get.call_count, 1)


def zip_with(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items(): z.writestr(name, data)
    return buf.getvalue()


class Downloading(Isolated):
    def setUp(self):
        super().setUp()
        for patcher in (patch.object(appupdate, "supported", lambda: True), patch.object(appupdate.sys, "platform", "win32")):
            patcher.start(); self.addCleanup(patcher.stop)
        appupdate.STATE.update(latest="0.9.0", assetUrl=GOOD + "AgentRelay-windows-x64.zip", sumsUrl=GOOD + "SHA256SUMS.txt", state="downloading")

    def run_download(self, archive, sums=None):
        digest = hashlib.sha256(archive).hexdigest() if sums is None else sums
        sums_text = f"{digest}  AgentRelay-windows-x64.zip\n"

        def fetch(url, dest, limit):
            pathlib.Path(dest).write_bytes(sums_text.encode() if url.endswith("SHA256SUMS.txt") else archive)
        with patch.object(appupdate, "_fetch_file", fetch):
            appupdate._run_download()
        return appupdate.status()

    def test_a_good_download_is_checked_unpacked_and_ready_but_nothing_restarts(self):
        s = self.run_download(zip_with({"AgentRelay/AgentRelay.exe": "MZ", "AgentRelay/data.txt": "x"}))
        self.assertEqual((s["ready"], s["error"]), ("0.9.0", ""))
        self.assertTrue((appupdate.UPDATES / "v0.9.0" / "AgentRelay" / "AgentRelay.exe").is_file())
        self.assertEqual(list(appupdate.UPDATES.glob("dl-*")), [])               # the work folder is gone

    def test_a_download_that_does_not_match_its_checksum_is_thrown_away(self):
        s = self.run_download(zip_with({"AgentRelay/AgentRelay.exe": "MZ"}), sums="0" * 64)
        self.assertEqual(s["ready"], ""); self.assertIn("checksum", s["error"])
        self.assertFalse((appupdate.UPDATES / "v0.9.0").exists())

    def test_a_release_without_a_checksum_line_is_refused(self):
        s = self.run_download(zip_with({"AgentRelay/AgentRelay.exe": "MZ"}), sums="")
        self.assertEqual(s["ready"], ""); self.assertIn("no checksum", s["error"])

    def test_a_file_that_tries_to_leave_the_folder_is_refused(self):
        s = self.run_download(zip_with({"../escape.txt": "x", "AgentRelay/AgentRelay.exe": "MZ"}))
        self.assertEqual(s["ready"], ""); self.assertTrue(s["error"])
        self.assertFalse((appupdate.UPDATES.parent / "escape.txt").exists())

    def test_a_package_without_the_app_is_refused(self):
        s = self.run_download(zip_with({"AgentRelay/readme.txt": "x"}))
        self.assertEqual(s["ready"], ""); self.assertIn("does not contain the app", s["error"])

    def test_a_tar_with_a_link_is_refused(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            info = tarfile.TarInfo("AgentRelay/AgentRelay"); info.type = tarfile.SYMTYPE; info.linkname = "/etc/passwd"; t.addfile(info)
        archive = buf.getvalue()
        target = self.root / "x"; target.mkdir()
        path = self.root / "a.tar.gz"; path.write_bytes(archive)
        with self.assertRaises(ValueError): appupdate._safe_extract(str(path), target)

    def test_only_one_window_downloads_at_a_time(self):
        appupdate.STATE.update(state="idle")
        self.assertTrue(appupdate._claim())
        self.assertFalse(appupdate._claim())
        with patch.object(appupdate.threading, "Thread") as thread:
            appupdate.download(); thread.assert_not_called()
        appupdate._release_claim()
        self.assertTrue(appupdate._claim())

    def test_an_old_unfinished_claim_does_not_block_forever(self):
        self.assertTrue(appupdate._claim())
        flag = appupdate.UPDATES / ".downloading"
        old = time.time() - 3600; os.utime(flag, (old, old))
        self.assertTrue(appupdate._claim())

    def test_only_the_newest_two_unpacked_versions_are_kept(self):
        for v in ("0.9.0", "0.9.1", "0.9.2"):
            folder = appupdate.UPDATES / ("v" + v) / "AgentRelay"; folder.mkdir(parents=True)
            (folder / "AgentRelay.exe").write_text("x")
            (appupdate.UPDATES / ("v" + v) / ".verified").write_text(json.dumps({"version": v, "exe": "AgentRelay/AgentRelay.exe"}))
        appupdate._prune(keep=2)
        self.assertEqual(sorted(appupdate._verified()), ["0.9.1", "0.9.2"])

    def test_an_unverified_folder_is_not_offered(self):
        folder = appupdate.UPDATES / "v0.9.5" / "AgentRelay"; folder.mkdir(parents=True); (folder / "AgentRelay.exe").write_text("x")
        self.assertEqual(appupdate.ready_version(), "")


class Restarting(Isolated):
    def ready(self):
        folder = appupdate.UPDATES / "v0.9.0" / "AgentRelay"; folder.mkdir(parents=True)
        (folder / "AgentRelay.exe").write_text("x")
        (appupdate.UPDATES / "v0.9.0" / ".verified").write_text(json.dumps({"version": "0.9.0", "exe": "AgentRelay/AgentRelay.exe"}))

    def test_nothing_is_started_when_no_verified_update_is_ready(self):
        with patch.object(appupdate.subprocess, "Popen") as popen:
            ok, message = appupdate.relaunch("")
        self.assertFalse(ok); popen.assert_not_called(); self.assertIn("No verified update", message)

    def test_the_new_version_is_started_for_the_same_project_and_detached(self):
        self.ready()
        with patch.object(appupdate.subprocess, "Popen") as popen:
            ok, message = appupdate.relaunch("C:/work/my project")
        self.assertTrue(ok)
        args = popen.call_args[0][0]
        self.assertTrue(args[0].endswith("AgentRelay.exe")); self.assertEqual(args[1:], ["--relay", "C:/work/my project"])
        self.assertIn("old version", message)

    def test_a_start_that_fails_is_reported(self):
        self.ready()
        with patch.object(appupdate.subprocess, "Popen", side_effect=OSError("blocked")):
            ok, message = appupdate.relaunch("")
        self.assertFalse(ok); self.assertIn("could not be started", message)


class Services(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.project = pathlib.Path(self.tmp.name)
        services.STARTING.clear(); services.FAILED.clear()
        self.addCleanup(services.STARTING.clear); self.addCleanup(services.FAILED.clear)

    def docker(self, installed=True, running=False):
        return (patch.object(services.osops, "which", lambda n: "docker" if installed and n == "docker" else None),
                patch.object(services, "_docker_desktop", lambda: "C:/Docker Desktop.exe" if installed else None),
                patch.object(services, "docker_running", lambda: running))

    def with_docker(self, **kw):
        patches = self.docker(**kw)
        for p in patches: p.start(); self.addCleanup(p.stop)

    def test_docker_that_is_not_installed_cannot_be_launched_and_says_so(self):
        self.with_docker(installed=False)
        row = services.status(None)[0]
        self.assertFalse(row["installed"]); self.assertFalse(row["canLaunch"]); self.assertIn("not installed", row["note"])

    def test_stopped_docker_can_be_launched_and_running_docker_cannot(self):
        self.with_docker(running=False)
        self.assertTrue(services.status(None)[0]["canLaunch"])
        self.with_docker(running=True)
        row = services.status(None)[0]
        self.assertTrue(row["running"]); self.assertFalse(row["canLaunch"])

    def test_launching_docker_opens_docker_desktop_and_shows_starting_until_it_answers(self):
        self.with_docker(running=False)
        with patch.object(services, "IS_WIN", True), patch.object(services.subprocess, "Popen") as popen:
            ok, message = services.launch("docker")
        self.assertTrue(ok); self.assertEqual(popen.call_args[0][0], ["C:/Docker Desktop.exe"])
        row = services.status(None)[0]
        self.assertTrue(row["starting"]); self.assertFalse(row["canLaunch"])             # no second click while it starts
        with patch.object(services, "docker_running", lambda: True):
            row = services.status(None)[0]
        self.assertTrue(row["running"]); self.assertFalse(row["starting"])

    def test_a_start_that_never_comes_up_gives_up_after_three_minutes_and_says_so(self):
        self.with_docker(running=False)
        services.STARTING["docker"] = time.time() - services.GIVE_UP - 5
        row = services.status(None)[0]
        self.assertFalse(row["starting"]); self.assertTrue(row["canLaunch"]); self.assertIn("three minutes", row["note"])

    def test_a_launch_that_cannot_start_reports_why_and_is_not_left_starting(self):
        self.with_docker(running=False)
        with patch.object(services, "IS_WIN", True), patch.object(services.subprocess, "Popen", side_effect=OSError("denied")):
            ok, message = services.launch("docker")
        self.assertFalse(ok); self.assertIn("denied", message)
        self.assertFalse(services.status(None)[0]["starting"])

    def test_linux_without_a_user_service_tells_you_the_command_instead_of_asking_for_a_password(self):
        self.with_docker(running=False)
        with patch.object(services, "IS_WIN", False), patch.object(services.osops, "which", lambda n: "docker" if n == "docker" else None):
            ok, message = services.launch("docker")
        self.assertFalse(ok); self.assertIn("sudo systemctl start docker", message)

    def test_the_project_containers_row_appears_only_when_the_project_has_a_compose_file(self):
        self.with_docker(running=True)
        self.assertEqual([r["id"] for r in services.status(self.project)], ["docker"])
        (self.project / "compose.yaml").write_text("services: {}\n")
        with patch.object(services, "containers_running", lambda p: False):
            rows = services.status(self.project)
        self.assertEqual([r["id"] for r in rows], ["docker", "containers"]); self.assertTrue(rows[1]["canLaunch"])

    def test_containers_wait_for_docker_first(self):
        self.with_docker(running=False)
        (self.project / "compose.yaml").write_text("services: {}\n")
        row = services.status(self.project)[1]
        self.assertFalse(row["canLaunch"]); self.assertIn("Start Docker first", row["note"])
        ok, message = services.launch("containers", self.project)
        self.assertFalse(ok)

    def test_launching_containers_runs_compose_up_in_the_project_folder(self):
        self.with_docker(running=True)
        (self.project / "compose.yaml").write_text("services: {}\n")
        calls = []
        done = threading.Event()

        def fake_run(args, timeout=10, cwd=None):
            calls.append((args, cwd))
            if args[:2] == ["compose", "up"]: done.set(); return (0, "")
            return (0, "")
        with patch.object(services, "_run", fake_run), patch.object(services, "containers_running", lambda p: False):
            ok, message = services.launch("containers", self.project)
            self.assertTrue(ok); self.assertTrue(done.wait(5))
        self.assertIn((["compose", "up", "-d"], str(self.project)), calls)

    def test_a_failed_compose_start_shows_the_last_line_of_what_docker_said(self):
        self.with_docker(running=True)
        (self.project / "compose.yaml").write_text("services: {}\n")
        done = threading.Event()

        def fake_run(args, timeout=10, cwd=None):
            if args[:2] == ["compose", "up"]: done.set(); return (1, "pulling\nport 5432 is already in use")
            return (0, "")
        with patch.object(services, "_run", fake_run), patch.object(services, "containers_running", lambda p: False):
            services.launch("containers", self.project); done.wait(5); time.sleep(0.2)
            row = services.status(self.project)[1]
        self.assertFalse(row["starting"]); self.assertIn("port 5432 is already in use", row["note"])

    def test_an_unknown_service_is_refused_and_nothing_is_run(self):
        with patch.object(services.subprocess, "Popen") as popen:
            ok, message = services.launch("rm -rf /")
        self.assertFalse(ok); popen.assert_not_called()


class Routes(unittest.TestCase):
    def serve(self, handler):
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close); self.addCleanup(http.shutdown)
        return f"http://127.0.0.1:{http.server_port}"

    def call(self, base, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=headers)) as r: return r.status, json.load(r)
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

    def test_status_and_services_answer_and_an_unknown_service_is_a_clear_refusal(self):
        base = self.serve(server.Handler)
        with patch.object(server.Handler, "relay", None), patch.object(services, "status", return_value=[{"id": "docker"}]):
            code, update = self.call(base, "/api/update/status"); self.assertEqual(code, 200); self.assertIn("supported", update)
            code, svc = self.call(base, "/api/services"); self.assertEqual((code, svc["services"][0]["id"]), (200, "docker"))
            code, out = self.call(base, "/api/services/launch", {"id": "nope"}); self.assertEqual(code, 400); self.assertFalse(out["ok"])

    def test_a_bad_update_mode_is_refused(self):
        base = self.serve(server.Handler)
        code, out = self.call(base, "/api/update/mode", {"mode": "always restart"})
        self.assertEqual(code, 400)

    def test_restart_without_a_verified_update_is_refused_and_the_app_does_not_quit(self):
        base = self.serve(server.Handler)
        quit_called = threading.Event()
        with patch.object(server.Handler, "on_quit", lambda: quit_called.set()), patch.object(appupdate, "ready_version", lambda: ""):
            code, out = self.call(base, "/api/update/apply", {})
        self.assertEqual(code, 400); self.assertFalse(quit_called.wait(0.3))

    def test_a_phone_cannot_update_launch_or_restart_anything(self):
        base = self.serve(server.PhoneHandler)
        for path, body in (("/api/update/apply", {}), ("/api/update/download", {}), ("/api/update/mode", {"mode": "off"}), ("/api/services/launch", {"id": "docker"})):
            code, _ = self.call(base, path, body)
            self.assertIn(code, (401, 403), path)
        for path in ("/api/update/status", "/api/services"):
            code, _ = self.call(base, path)
            self.assertIn(code, (401, 403), path)


class Page(unittest.TestCase):
    PAGE = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_the_banner_the_settings_tab_and_the_launch_card_are_there(self):
        for piece in ('id="updatebar"', 'id="updatecard"', 'label:"App updates"', 'id="svccard"', "Restart to update", 'name="upmode"', 'data-svc="'):
            self.assertIn(piece, self.PAGE, piece)

    def test_restarting_asks_first_and_starting_containers_asks_first(self):
        self.assertIn('heading:"Restart to update?"', self.PAGE)
        self.assertIn('heading:"Start the project containers?"', self.PAGE)

    def test_the_build_scripts_include_the_new_modules(self):
        for script in ("build-app.ps1", "build-app.sh"):
            text = (ROOT / script).read_text(encoding="utf-8")
            self.assertIn("--hidden-import appupdate --hidden-import services", text, script)


if __name__ == "__main__":
    unittest.main()
