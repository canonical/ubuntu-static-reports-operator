# Copyright 2025 Canonical
# See LICENSE file for licensing details.

"""Unit tests for `src/staticreports.py`.

These tests mock external side-effects (apt, systemd, os, shutil, and
pathlib writes) so they can run as unit tests without touching the host.
"""

from pathlib import Path
from subprocess import CalledProcessError
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from charms.operator_libs_linux.v1.systemd import SystemdError

import staticreports
from staticreports import StaticReports


def test_install_packages_calls_apt_update_before_adding_packages(monkeypatch):
    called = []

    def fake_update():
        called.append("update")

    def fake_add_package(pkg):
        called.append(pkg)

    monkeypatch.setattr(staticreports.apt, "update", fake_update)
    monkeypatch.setattr(staticreports.apt, "add_package", fake_add_package)
    sr = staticreports.StaticReports()

    sr._install_packages()

    assert called[0] == "update"
    assert set(called[1:]) == set(staticreports.PACKAGES)


def test_install_packages_raises_when_apt_update_fails(monkeypatch):
    monkeypatch.setattr(
        staticreports.apt, "update", Mock(side_effect=CalledProcessError(1, "apt"))
    )
    sr = staticreports.StaticReports()

    with pytest.raises(CalledProcessError):
        sr._install_packages()


UNATTENDED_UPGRADES_SAMPLE_CONFIG = """Unattended-Upgrade::Allowed-Origins {
    "${distro_id}:${distro_codename}";
    "${distro_id}:${distro_codename}-security";
    // only security is enabled by default
    "${distro_id}ESMApps:${distro_codename}-apps-security";
    "${distro_id}ESM:${distro_codename}-infra-security";
//  "${distro_id}:${distro_codename}-updates";
//  "${distro_id}:${distro_codename}-proposed";
//  "${distro_id}:${distro_codename}-backports";
};
"""


def test_configure_unattended_upgrades_enables_auto_updates_via_dpkg_reconfigure(monkeypatch):
    run_calls = []

    def fake_run(cmd, **kwargs):
        run_calls.append(cmd)
        return Mock()

    monkeypatch.setattr(staticreports, "run", fake_run)
    monkeypatch.setattr(
        staticreports.Path, "read_text", lambda self: UNATTENDED_UPGRADES_SAMPLE_CONFIG
    )
    monkeypatch.setattr(staticreports.Path, "write_text", lambda self, text: None)
    sr = staticreports.StaticReports()

    sr._configure_unattended_upgrades()

    assert ["debconf-set-selections"] in run_calls
    assert ["dpkg-reconfigure", "-f", "noninteractive", "unattended-upgrades"] in run_calls


def test_configure_unattended_upgrades_enables_updates_pocket_in_allowed_origins(monkeypatch):
    monkeypatch.setattr(staticreports, "run", lambda *a, **k: Mock())
    monkeypatch.setattr(
        staticreports.Path, "read_text", lambda self: UNATTENDED_UPGRADES_SAMPLE_CONFIG
    )
    written = {}
    monkeypatch.setattr(
        staticreports.Path, "write_text", lambda self, text: written.__setitem__(str(self), text)
    )
    sr = staticreports.StaticReports()

    sr._configure_unattended_upgrades()

    content = written[str(staticreports.UNATTENDED_UPGRADES_CONFIG_PATH)]
    assert '    "${distro_id}:${distro_codename}-updates";' in content
    assert '//  "${distro_id}:${distro_codename}-proposed";' in content
    assert '//  "${distro_id}:${distro_codename}-backports";' in content


def test_configure_unattended_upgrades_raises_when_dpkg_reconfigure_fails(monkeypatch):
    def bad_run(cmd, **kwargs):
        if cmd[0] == "dpkg-reconfigure":
            raise CalledProcessError(1, cmd)
        return Mock()

    monkeypatch.setattr(staticreports, "run", bad_run)
    sr = staticreports.StaticReports()

    with pytest.raises(CalledProcessError):
        sr._configure_unattended_upgrades()


def test_install_creates_srv_directories_and_copies_scripts(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)

    run_mock = Mock()
    monkeypatch.setattr(staticreports, "run", run_mock)

    ops = []

    monkeypatch.setattr(
        staticreports.os,
        "makedirs",
        lambda dir_path, exist_ok=True: ops.append(("makedirs", dir_path)),
    )
    monkeypatch.setattr(
        staticreports.shutil, "chown", lambda path, u, g: ops.append(("chown", path, u, g))
    )
    monkeypatch.setattr(
        staticreports.shutil, "copy", lambda src, dst: ops.append(("copy", src, dst))
    )
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: ops.append(("unlink", str(self))),
    )
    sr = staticreports.StaticReports()

    sr.install()

    for dir_path, dir_user, dir_group in staticreports.SRV_DIRS:
        assert ("makedirs", dir_path) in ops
        if dir_user is not None:
            assert ("chown", dir_path, dir_user, dir_group) in ops

    assert ("copy", "src/script/apply-germinate-backport", "/usr/bin") in ops
    assert (
        "copy",
        "src/patches/germinate-cross-flavour-blacklist.patch",
        staticreports.GERMINATE_BACKPORT_PATCH,
    ) in ops
    assert ("copy", "src/script/lp_series.py", "/usr/bin") in ops
    assert ("copy", "src/staticreports_health.py", staticreports.HEALTH_MODULE_INSTALL_PATH) in ops
    assert ("copy", "src/script/static-reports-diagnose", "/usr/bin") in ops
    assert ("copy", "src/script/update-checkout", "/usr/bin") in ops
    assert ("copy", "src/script/update-bugpatterns", "/usr/bin") in ops
    assert ("copy", "src/script/update-sync-blocklist", "/usr/bin") in ops
    assert ("copy", "src/script/update-seeds", "/usr/bin") in ops
    assert ("copy", "src/script/update-archive-mirror", "/usr/bin") in ops
    assert ("copy", "src/script/germinate-ubuntu", "/usr/bin") in ops
    assert ("copy", "src/script/update-germinate", "/usr/bin") in ops
    assert ("copy", "src/script/update-mismatches", "/usr/bin") in ops
    assert ("copy", "src/script/update-nbs", "/usr/bin") in ops
    assert ("copy", "src/script/seeded-in-ubuntu-indexer", "/usr/bin") in ops
    assert (
        "copy",
        "src/nginx/staticreports.conf",
        staticreports.NGINX_SITE_CONFIG_PATH,
    ) in ops
    assert (
        "copy",
        "src/nginx/robots.txt",
        staticreports.ROBOTS_TXT_WEB_PATH,
    ) in ops
    assert ("chown", staticreports.ROBOTS_TXT_WEB_PATH, "ubuntu", "ubuntu") in ops

    assert run_mock.called


def test_install_raises_when_script_copy_fails(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dir_path, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports, "run", lambda *a, **k: Mock())
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: None,
    )

    def bad_copy(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(staticreports.shutil, "copy", bad_copy)
    sr = staticreports.StaticReports()

    with pytest.raises(OSError):
        sr.install()


def test_start_restarts_nginx_and_starts_all_report_services(monkeypatch):
    calls = []

    monkeypatch.setattr(
        staticreports.systemd, "service_restart", lambda *args: calls.append(("restart",) + args)
    )
    monkeypatch.setattr(
        staticreports.systemd, "service_start", lambda *args: calls.append(("start",) + args)
    )
    sr = staticreports.StaticReports()

    sr.start()

    assert ("restart", "nginx") in calls
    for svc in staticreports.UBUNTU_STATIC_REPORT_SERVICES:
        assert any(
            call
            for call in calls
            if call[0] == "start" and svc + ".service" in call and "--no-block" in call
        )


@pytest.mark.parametrize(
    "exception",
    [CalledProcessError(1, "systemctl"), SystemdError("systemctl failed")],
)
def test_start_raises_when_systemd_service_start_fails(monkeypatch, exception):
    monkeypatch.setattr(staticreports.systemd, "service_restart", lambda *args: None)

    def bad_start(*args):
        raise exception

    monkeypatch.setattr(staticreports.systemd, "service_start", bad_start)
    sr = staticreports.StaticReports()

    with pytest.raises(type(exception)):
        sr.start()


def test_run_report_starts_only_the_selected_service(monkeypatch):
    starts = []
    monkeypatch.setattr(staticreports.StaticReports, "_report_is_active", lambda self, unit: False)
    monkeypatch.setattr(staticreports.systemd, "service_start", lambda *args: starts.append(args))
    sr = staticreports.StaticReports()

    sr.run_report("update-nbs")

    assert starts == [("update-nbs.service", "--wait")]


def test_run_report_refuses_to_interrupt_active_service(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_report_is_active", lambda self, unit: True)
    start = Mock()
    monkeypatch.setattr(staticreports.systemd, "service_start", start)
    sr = staticreports.StaticReports()

    with pytest.raises(staticreports.ReportAlreadyRunningError, match="restart=true"):
        sr.run_report("update-nbs")
    start.assert_not_called()


@pytest.mark.parametrize(
    "state,expected",
    [("active", True), ("activating", True), ("deactivating", True), ("inactive", False)],
)
def test_report_is_active_covers_oneshot_state_changes(monkeypatch, state, expected):
    run_mock = Mock(return_value=SimpleNamespace(stdout=f"{state}\n"))
    monkeypatch.setattr(staticreports, "run", run_mock)

    assert StaticReports()._report_is_active("update-nbs.service") is expected
    assert run_mock.call_args.kwargs["timeout"] == 10


def test_run_report_explicitly_restarts_selected_service(monkeypatch):
    restarts = []
    monkeypatch.setattr(
        staticreports.systemd, "service_restart", lambda *args: restarts.append(args)
    )
    sr = staticreports.StaticReports()

    sr.run_report("sru-report", restart=True)

    assert restarts == [("sru-report.service", "--wait")]


def test_run_report_rejects_unknown_service():
    with pytest.raises(ValueError, match="Unknown static report service"):
        staticreports.StaticReports().run_report("not-a-report")


def test_setup_systemd_unit_writes_service_and_timer_with_proxy_environment(monkeypatch):
    monkeypatch.setenv("JUJU_CHARM_HTTP_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("JUJU_CHARM_HTTPS_PROXY", "https://secure.example:8443")

    sr = staticreports.StaticReports()

    def fake_read_text(self, encoding=None):
        return "[Service]\nExecStart=/bin/true" if self.suffix == ".service" else "[Timer]"

    written = {}

    def fake_write_text(self, text, encoding=None):
        written[str(self)] = text

    monkeypatch.setattr(staticreports.Path, "read_text", fake_read_text)
    monkeypatch.setattr(staticreports.Path, "write_text", fake_write_text)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=False, exist_ok=False: None
    )

    enabled = []

    def fake_enable(*args, **kwargs):
        enabled.append(args)

    monkeypatch.setattr(staticreports.systemd, "service_enable", fake_enable)

    sr.setup_systemd_unit("update-seeds")

    svc_path = "/etc/systemd/system/update-seeds.service"
    timer_path = "/etc/systemd/system/update-seeds.timer"
    assert svc_path in written
    assert timer_path in written
    assert "Environment=HTTP_PROXY=http://proxy.example:8080" in written[svc_path]
    assert "Environment=HTTPS_PROXY=https://secure.example:8443" in written[svc_path]
    assert enabled and enabled[0][0] == "--now"


def test_setup_systemd_unit_writes_rsync_proxy_environment_variable(monkeypatch):
    """When HTTP proxy is configured, rsync proxy should also be injected into systemd units."""
    monkeypatch.setenv("JUJU_CHARM_HTTP_PROXY", "http://proxy.example:8080")

    sr = staticreports.StaticReports()

    def fake_read_text(self, encoding=None):
        return "[Service]\nExecStart=/bin/true" if self.suffix == ".service" else "[Timer]"

    written = {}

    def fake_write_text(self, text, encoding=None):
        written[str(self)] = text

    monkeypatch.setattr(staticreports.Path, "read_text", fake_read_text)
    monkeypatch.setattr(staticreports.Path, "write_text", fake_write_text)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=False, exist_ok=False: None
    )
    monkeypatch.setattr(staticreports.systemd, "service_enable", lambda *args, **kwargs: None)

    sr.setup_systemd_unit("update-seeds")

    svc_path = "/etc/systemd/system/update-seeds.service"
    assert "Environment=RSYNC_PROXY=proxy.example:8080" in written[svc_path]


def test_setup_systemd_unit_without_proxy_environment_variables(monkeypatch):
    """When no proxy is configured, no proxy environment variables should be injected."""
    sr = staticreports.StaticReports()

    def fake_read_text(self, encoding=None):
        return "[Service]\nExecStart=/bin/true" if self.suffix == ".service" else "[Timer]"

    written = {}

    def fake_write_text(self, text, encoding=None):
        written[str(self)] = text

    monkeypatch.setattr(staticreports.Path, "read_text", fake_read_text)
    monkeypatch.setattr(staticreports.Path, "write_text", fake_write_text)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=False, exist_ok=False: None
    )
    monkeypatch.setattr(staticreports.systemd, "service_enable", lambda *args, **kwargs: None)

    sr.setup_systemd_unit("update-seeds")

    svc_path = "/etc/systemd/system/update-seeds.service"
    assert "Environment=HTTP_PROXY" not in written[svc_path]
    assert "Environment=HTTPS_PROXY" not in written[svc_path]
    assert "Environment=RSYNC_PROXY" not in written[svc_path]


def test_setup_systemd_units_configures_all_report_services_then_reloads(monkeypatch):
    called = []
    monkeypatch.setattr(
        staticreports.StaticReports, "setup_systemd_unit", lambda self, s: called.append(s)
    )
    monkeypatch.setattr(
        staticreports.systemd, "daemon_reload", lambda: called.append("daemon-reload")
    )
    sr = staticreports.StaticReports()

    sr.setup_systemd_units()

    expected = set(staticreports.UBUNTU_STATIC_REPORT_SERVICES)
    expected.add(staticreports.ARCHIVE_TOOLS_UPDATE_SERVICE)
    assert set(called[:-1]) == expected
    assert called.count("daemon-reload") == 1
    assert called[-1] == "daemon-reload"


def test_install_packages_raises_when_package_not_found(monkeypatch):
    monkeypatch.setattr(staticreports.apt, "update", lambda: None)

    def bad_add(pkg):
        raise staticreports.PackageNotFoundError(pkg)

    monkeypatch.setattr(staticreports.apt, "add_package", bad_add)
    sr = staticreports.StaticReports()

    with pytest.raises(staticreports.PackageNotFoundError):
        sr._install_packages()


def test_install_packages_raises_when_package_installation_fails(monkeypatch):
    monkeypatch.setattr(staticreports.apt, "update", lambda: None)

    def bad_add(pkg):
        raise staticreports.PackageError("install failed")

    monkeypatch.setattr(staticreports.apt, "add_package", bad_add)
    sr = staticreports.StaticReports()

    with pytest.raises(staticreports.PackageError):
        sr._install_packages()


def test_install_raises_when_directory_creation_fails(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports.shutil, "copy", lambda src, dst: None)
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: None,
    )

    def boom(dir_path, exist_ok=True):
        raise OSError("no space")

    monkeypatch.setattr(staticreports.os, "makedirs", boom)
    sr = staticreports.StaticReports()

    with pytest.raises(OSError):
        sr.install()


def test_setup_storage_creates_srv_directories_with_ownership(monkeypatch):
    made = []
    chowned = []
    monkeypatch.setattr(
        staticreports.os,
        "makedirs",
        lambda dir_path, exist_ok=True: made.append(dir_path),
    )
    monkeypatch.setattr(
        staticreports.shutil, "chown", lambda path, u, g: chowned.append((path, u, g))
    )
    sr = staticreports.StaticReports()

    sr.setup_storage()

    for dir_path, dir_user, dir_group in staticreports.SRV_DIRS:
        assert dir_path in made
        if dir_user is not None:
            assert (dir_path, dir_user, dir_group) in chowned


def test_setup_storage_raises_when_directory_creation_fails(monkeypatch):
    def boom(dir_path, exist_ok=True):
        raise OSError("no space")

    monkeypatch.setattr(staticreports.os, "makedirs", boom)
    sr = staticreports.StaticReports()

    with pytest.raises(OSError):
        sr.setup_storage()


def test_configure_url_logs_configured_url(caplog):
    sr = staticreports.StaticReports()
    caplog.clear()

    with caplog.at_level("DEBUG"):
        sr.configure_url("http://example.local:80")

    assert "The url in use is http://example.local:80" in caplog.text


def test_configure_mismatches_writes_archive_root_from_mirror_dir(monkeypatch):
    written = {}
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    sr = staticreports.StaticReports()

    sr.configure_mismatches("/srv/mirror")

    content = written[staticreports.MISMATCHES_ENV_PATH]
    assert content == "ARCHIVE_ROOT=/srv/mirror/germinate/current\n"


def test_configure_seeded_in_ubuntu_indexer_writes_archive_root_from_mirror_dir(monkeypatch):
    written = {}
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    sr = staticreports.StaticReports()

    sr.configure_seeded_in_ubuntu_indexer("/srv/mirror")

    content = written[staticreports.SEEDED_IN_UBUNTU_INDEXER_ENV_PATH]
    assert content == "ARCHIVE_ROOT=/srv/mirror/germinate/current\n"


def test_configure_archive_mirror_writes_overrides(monkeypatch):
    written = {}
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    relinked = {}
    monkeypatch.setattr(
        staticreports, "_relink", lambda link, target: relinked.__setitem__(str(link), target)
    )
    monkeypatch.setattr(staticreports.os, "makedirs", lambda path, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    sr = staticreports.StaticReports()

    sr.configure_archive_mirror(
        "rsync://host/dists/",
        "/srv/staticreports",
        ports_rsync_source="rsync://ports-host/ubuntu-ports/dists/",
    )

    content = written[staticreports.ARCHIVE_MIRROR_ENV_PATH]
    assert "RSYNC_ARCHIVE_SOURCE=rsync://host/dists/" in content
    assert "RSYNC_PORTS_SOURCE=rsync://ports-host/ubuntu-ports/dists/" in content
    assert "MIRROR_DIR=/srv/staticreports" in content
    assert (
        relinked[str(staticreports.GERMINATE_WEB_PATH)] == "/srv/staticreports/germinate/current"
    )


def test_configure_archive_mirror_relinks_germinate_to_default_when_mirror_dir_empty(monkeypatch):
    written = {}
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    relinked = {}
    monkeypatch.setattr(
        staticreports, "_relink", lambda link, target: relinked.__setitem__(str(link), target)
    )
    monkeypatch.setattr(staticreports.os, "makedirs", lambda path, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    sr = staticreports.StaticReports()

    sr.configure_archive_mirror("", "", ports_rsync_source="")
    assert written[staticreports.ARCHIVE_MIRROR_ENV_PATH] == "RSYNC_PORTS_SOURCE=\n"
    assert (
        relinked[str(staticreports.GERMINATE_WEB_PATH)]
        == f"{staticreports.DEFAULT_MIRROR_DIR}/germinate/current"
    )


def test_update_germinate_is_a_registered_report_service():
    assert "update-germinate" in staticreports.UBUNTU_STATIC_REPORT_SERVICES


def test_update_mismatches_is_a_registered_report_service():
    assert "update-mismatches" in staticreports.UBUNTU_STATIC_REPORT_SERVICES


def test_update_nbs_is_a_registered_report_service():
    assert "update-nbs" in staticreports.UBUNTU_STATIC_REPORT_SERVICES


def test_seeded_in_ubuntu_indexer_is_a_registered_report_service():
    assert "seeded-in-ubuntu-indexer" in staticreports.UBUNTU_STATIC_REPORT_SERVICES


@pytest.mark.parametrize(
    "exception",
    [CalledProcessError(3, "systemctl"), SystemdError("systemctl failed")],
)
def test_setup_systemd_unit_raises_when_service_enable_fails(monkeypatch, exception):
    monkeypatch.setattr(staticreports.Path, "read_text", lambda self, encoding=None: "[Service]")
    monkeypatch.setattr(staticreports.Path, "write_text", lambda self, t, encoding=None: None)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )

    monkeypatch.setenv("JUJU_CHARM_HTTP_PROXY", "http://p:1")

    def bad_enable(*args, **kwargs):
        raise exception

    monkeypatch.setattr(staticreports.systemd, "service_enable", bad_enable)
    sr = staticreports.StaticReports()

    with pytest.raises(type(exception)):
        sr.setup_systemd_unit("update-seeds")


def test_setup_systemd_unit_skips_enabling_when_existing_unit_manually_disabled(monkeypatch):
    """A unit already present on disk and disabled via systemctl should stay disabled."""
    monkeypatch.setattr(
        staticreports.Path, "read_text", lambda self, encoding=None: "[Service]\n[Timer]"
    )
    written = {}
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )

    def fake_exists(self):
        # Both the shipped timer definition and the already-installed unit exist.
        return (
            self.parent.name == "systemd"
            or str(self) == "/etc/systemd/system/update-seeds.service"
        )

    monkeypatch.setattr(staticreports.Path, "exists", fake_exists)

    enabled = []
    monkeypatch.setattr(
        staticreports.systemd, "service_enable", lambda *args, **kwargs: enabled.append(args)
    )

    fake_result = SimpleNamespace(stdout="disabled\n")
    monkeypatch.setattr(staticreports, "run", lambda *args, **kwargs: fake_result)

    sr = staticreports.StaticReports()
    sr.setup_systemd_unit("update-seeds")

    assert enabled == []
    assert "/etc/systemd/system/update-seeds.service" in written


def test_setup_systemd_unit_enables_existing_unit_when_still_enabled(monkeypatch):
    """A previously-installed unit that is still enabled continues to be (re-)enabled."""
    monkeypatch.setattr(
        staticreports.Path, "read_text", lambda self, encoding=None: "[Service]\n[Timer]"
    )
    monkeypatch.setattr(staticreports.Path, "write_text", lambda self, text, encoding=None: None)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )

    def fake_exists(self):
        return (
            self.parent.name == "systemd"
            or str(self) == "/etc/systemd/system/update-seeds.service"
        )

    monkeypatch.setattr(staticreports.Path, "exists", fake_exists)

    enabled = []
    monkeypatch.setattr(
        staticreports.systemd, "service_enable", lambda *args, **kwargs: enabled.append(args)
    )

    fake_result = SimpleNamespace(stdout="enabled\n")
    monkeypatch.setattr(staticreports, "run", lambda *args, **kwargs: fake_result)

    sr = staticreports.StaticReports()
    sr.setup_systemd_unit("update-seeds")

    assert enabled and enabled[0][0] == "--now"


def test_setup_systemd_unit_enables_new_unit_without_checking_enabled_state(monkeypatch):
    """A unit not yet installed (new service) is enabled without querying systemctl."""
    monkeypatch.setattr(
        staticreports.Path, "read_text", lambda self, encoding=None: "[Service]\n[Timer]"
    )
    monkeypatch.setattr(staticreports.Path, "write_text", lambda self, text, encoding=None: None)
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=True, exist_ok=True: None
    )
    monkeypatch.setattr(staticreports.Path, "exists", lambda self: self.parent.name == "systemd")

    enabled = []
    monkeypatch.setattr(
        staticreports.systemd, "service_enable", lambda *args, **kwargs: enabled.append(args)
    )

    def fail_run(*args, **kwargs):
        raise AssertionError("systemctl is-enabled should not be queried for a new unit")

    monkeypatch.setattr(staticreports, "run", fail_run)

    sr = staticreports.StaticReports()
    sr.setup_systemd_unit("update-seeds")

    assert enabled and enabled[0][0] == "--now"


def test_run_report_propagates_service_start_failure(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_report_is_active", lambda self, unit: False)
    monkeypatch.setattr(
        staticreports.systemd,
        "service_start",
        Mock(side_effect=CalledProcessError(5, "systemctl")),
    )
    with pytest.raises(CalledProcessError):
        staticreports.StaticReports().run_report("update-nbs")


def test_install_clones_git_repositories_into_configured_targets(monkeypatch, tmp_path):
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dname, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)

    ops = []
    monkeypatch.setattr(
        staticreports.shutil, "copy", lambda src, dst: ops.append(("copy", str(src), str(dst)))
    )
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: ops.append(("unlink", str(self))),
    )

    repo_target = tmp_path / "ubuntu-archive-tools"
    monkeypatch.setattr(
        staticreports,
        "REPO_URLS",
        [("https://git.launchpad.net/ubuntu-archive-tools", "main", repo_target)],
    )

    run_calls = []

    def fake_run(cmd, **kwargs):
        run_calls.append(cmd)
        return Mock()

    monkeypatch.setattr(staticreports, "run", fake_run)
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    sr = staticreports.StaticReports()

    sr.install()

    assert any(
        isinstance(cmd, (list, tuple)) and "clone" in cmd and Path(cmd[-1]) == repo_target
        for cmd in run_calls
    ), f"expected clone to {repo_target}, got {run_calls}"


def test_install_raises_when_git_clone_fails(monkeypatch):
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dname, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports.shutil, "copy", lambda src, dst: None)
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: None,
    )
    monkeypatch.setattr(staticreports.time, "sleep", lambda s: None)

    attempts = []

    def bad_run(cmd, **kwargs):
        attempts.append(cmd)
        raise CalledProcessError(2, "git")

    monkeypatch.setattr(staticreports, "run", bad_run)
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    sr = staticreports.StaticReports()

    with pytest.raises(CalledProcessError):
        sr.install()

    assert len(attempts) == 3, "git clone must be retried 3 times before giving up"


def test_install_survives_transient_git_failures(monkeypatch, tmp_path):
    """A transient Launchpad 504 on the first clone attempt is retried away."""
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dname, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(
        staticreports.shutil, "copy", lambda src, dst: ops.append(("copy", str(src), str(dst)))
    )
    monkeypatch.setattr(
        staticreports.Path,
        "unlink",
        lambda self, missing_ok=True: None,
    )
    monkeypatch.setattr(staticreports.time, "sleep", lambda s: None)

    ops = []
    repo_target = tmp_path / "fake-repo"
    monkeypatch.setattr(
        staticreports,
        "REPO_URLS",
        [("https://git.launchpad.net/ubuntu-archive-tools", "main", repo_target)],
    )

    calls = []

    def flaky_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            raise CalledProcessError(128, "git")
        return Mock()

    monkeypatch.setattr(staticreports, "run", flaky_run)
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    sr = staticreports.StaticReports()

    sr.install()

    assert len(calls) == 2, "second attempt must succeed"
    assert calls[0] == calls[1]


def test_staticreports_init_configures_proxy_environment_from_juju_vars(monkeypatch):
    monkeypatch.setenv("JUJU_CHARM_HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("JUJU_CHARM_HTTPS_PROXY", "https://secure.example:3129")

    sr = StaticReports()

    assert "http" in sr.proxies
    assert "https" in sr.proxies
    assert sr.env.get("HTTP_PROXY") == "http://proxy.example:3128"
    assert sr.env.get("HTTPS_PROXY") == "https://secure.example:3129"


@patch("staticreports.pathops.LocalPath")
def test_configure_lpoauthkey_returns_false_on_write_errors(localpathmock, monkeypatch):
    """Test configure_lpoauthkey handles write errors gracefully.

    configure_lpoauthkey should gracefully handle file write errors by returning False
    instead of raising exceptions, allowing the charm to detect and report the failure.
    """
    inst = localpathmock.return_value
    inst.parent = Path("/nonexistent/home/ubuntu")
    sr = StaticReports()
    monkeypatch.setattr(staticreports.os, "makedirs", lambda *a, **k: None)

    for error in (FileNotFoundError(), LookupError(), PermissionError()):
        inst.write_text.side_effect = error
        assert sr.configure_lpoauthkey("data") is False


def test_clear_lpoauthkey_removes_only_charm_managed_file(monkeypatch):
    unlink = Mock()
    monkeypatch.setattr(staticreports.Path, "unlink", unlink)

    assert StaticReports().clear_lpoauthkey() is True

    unlink.assert_called_once_with(missing_ok=True)


def test_clear_lpoauthkey_returns_false_on_removal_error(monkeypatch):
    monkeypatch.setattr(staticreports.Path, "unlink", Mock(side_effect=PermissionError()))

    assert StaticReports().clear_lpoauthkey() is False


def test_sru_report_is_a_managed_static_report_service():
    assert "sru-report" in staticreports.UBUNTU_STATIC_REPORT_SERVICES


def test_install_copies_sru_report_script_to_usr_bin(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)
    monkeypatch.setattr(staticreports, "run", Mock())
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dir_path, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports.Path, "unlink", lambda self, missing_ok=True: None)

    copies = []
    monkeypatch.setattr(staticreports.shutil, "copy", lambda src, dst: copies.append((src, dst)))
    sr = staticreports.StaticReports()

    sr.install()

    assert ("src/script/sru-report", "/usr/bin") in copies


def test_install_creates_pending_sru_output_directory(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    monkeypatch.setattr(staticreports.StaticReports, "_ensure_swap", lambda self: None)
    monkeypatch.setattr(staticreports, "run", Mock())
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports.shutil, "copy", lambda src, dst: None)
    monkeypatch.setattr(staticreports.Path, "unlink", lambda self, missing_ok=True: None)

    created = []
    monkeypatch.setattr(
        staticreports.os, "makedirs", lambda dir_path, exist_ok=True: created.append(dir_path)
    )
    sr = staticreports.StaticReports()

    sr.install()

    assert Path("/srv/staticreports/www/pending-sru") in created


def test_setup_systemd_unit_for_sru_report_uses_no_launchpad_credentials(monkeypatch):
    """The pending-SRU report logs into Launchpad anonymously.

    Its unit must therefore not reference the shared Launchpad OAuth
    credentials used by the other reports.
    """
    written = {}
    monkeypatch.setattr(
        staticreports.Path,
        "write_text",
        lambda self, text, encoding=None: written.__setitem__(str(self), text),
    )
    monkeypatch.setattr(
        staticreports.Path, "mkdir", lambda self, parents=False, exist_ok=False: None
    )
    monkeypatch.setattr(staticreports.systemd, "service_enable", lambda *args, **kwargs: None)
    sr = staticreports.StaticReports()

    sr.setup_systemd_unit("sru-report")

    svc = written["/etc/systemd/system/sru-report.service"]
    assert "OUTPUTDIR=/srv/staticreports/www/pending-sru" in svc
    assert "/usr/bin/sru-report" in svc
    assert "LP_CREDENTIALS_FILE" not in svc
    assert "lp-ubuntu-archive-unprivileged-bot.oauth" not in svc


# --- Swap file management ---


def _record_run(monkeypatch, failures=None):
    """Record every run() command; optionally fail the first N calls per command."""
    failures = dict(failures or {})
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(list(cmd))
        if failures.get(cmd[0], 0) > 0:
            failures[cmd[0]] -= 1
            raise CalledProcessError(1, cmd)
        return Mock()

    monkeypatch.setattr(staticreports, "run", fake_run)
    return commands


def _setup_ensure_swap(monkeypatch, tmp_path, swapfile_exists, active, fstab="", failures=None):
    """Mock the environment for _ensure_swap and return its observable state.

    All paths (swapfile and fstab) are redirected to the per-test tmp_path
    directory, so the tests never touch the host filesystem, and every
    external command is intercepted by _record_run.
    """
    swapfile = tmp_path / "swapfile.swp"
    if swapfile_exists:
        swapfile.write_text("")
    fstab_path = tmp_path / "fstab"
    fstab_path.write_text(fstab)
    monkeypatch.setattr(staticreports, "SWAPFILE", swapfile)
    monkeypatch.setattr(staticreports, "FSTAB_PATH", fstab_path)

    commands = _record_run(monkeypatch, failures=failures)

    chmods = []
    monkeypatch.setattr(staticreports.os, "chmod", lambda p, mode: chmods.append((str(p), mode)))
    monkeypatch.setattr(staticreports.StaticReports, "_swap_is_active", lambda self: active)

    sr = staticreports.StaticReports()
    return sr, fstab_path, commands, chmods


def test_swap_is_active_detects_active_swapfile(monkeypatch):
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(list(cmd))
        return SimpleNamespace(stdout="/swapfile.swp\n")

    monkeypatch.setattr(staticreports, "run", fake_run)
    sr = staticreports.StaticReports()

    assert sr._swap_is_active() is True
    assert commands == [["swapon", "--noheadings", "--show=NAME"]]


def test_swap_is_active_false_for_other_swap_devices(monkeypatch):
    monkeypatch.setattr(
        staticreports, "run", lambda cmd, **kwargs: SimpleNamespace(stdout="/dev/sda2\n")
    )
    sr = staticreports.StaticReports()

    assert sr._swap_is_active() is False


def test_swap_is_active_raises_when_swapon_query_fails(monkeypatch):
    def bad_run(cmd, **kwargs):
        raise CalledProcessError(1, cmd)

    monkeypatch.setattr(staticreports, "run", bad_run)
    sr = staticreports.StaticReports()

    with pytest.raises(CalledProcessError):
        sr._swap_is_active()


def test_ensure_swap_noop_when_already_active(monkeypatch, tmp_path):
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=True, active=True
    )

    sr._ensure_swap()

    assert [cmd[0] for cmd in commands] == []
    assert chmods == []
    assert fstab_path.read_text() == staticreports.SWAP_FSTAB_ENTRY + "\n"


def test_ensure_swap_creates_missing_swapfile(monkeypatch, tmp_path):
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=False, active=False
    )

    sr._ensure_swap()

    assert [cmd[0] for cmd in commands] == ["fallocate", "mkswap", "swapon"]
    assert commands[0] == ["fallocate", "-l", staticreports.SWAP_SIZE, str(staticreports.SWAPFILE)]
    assert (str(staticreports.SWAPFILE), 0o600) in chmods
    assert fstab_path.read_text() == staticreports.SWAP_FSTAB_ENTRY + "\n"


@pytest.mark.parametrize("failing_step", ["fallocate", "mkswap", "swapon"])
def test_ensure_swap_tolerates_creation_and_activation_failures(
    monkeypatch, tmp_path, failing_step
):
    """Swap is best effort: failures warn instead of failing the install.

    A newly created swapfile is removed again so no dead 8G file is left
    behind; the fstab entry is only written when swap actually activates.
    """
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=False, active=False, failures={failing_step: 1}
    )

    sr._ensure_swap()

    assert fstab_path.read_text() == ""
    assert not staticreports.SWAPFILE.exists()


def test_ensure_swap_activates_existing_inactive_swapfile_without_touching_it(
    monkeypatch, tmp_path
):
    """An existing swapfile is kept as-is: only activated and persisted."""
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=True, active=False
    )

    sr._ensure_swap()

    assert [cmd[0] for cmd in commands] == ["swapon"]
    assert chmods == []
    assert fstab_path.read_text() == staticreports.SWAP_FSTAB_ENTRY + "\n"


def test_ensure_swap_tolerates_activation_failure_on_existing_file(monkeypatch, tmp_path):
    """A failing swapon (e.g. inside a container) keeps the existing file as-is.

    The fstab entry is skipped and the call must not raise.
    """
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=True, active=False, failures={"swapon": 1}
    )

    sr._ensure_swap()

    assert [cmd[0] for cmd in commands] == ["swapon"]
    assert staticreports.SWAPFILE.exists()
    assert fstab_path.read_text() == ""


def test_ensure_swap_does_not_duplicate_fstab_entry(monkeypatch, tmp_path):
    fstab = f"UUID=1234 / ext4 defaults 0 1\n{staticreports.SWAP_FSTAB_ENTRY}\n"
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=True, active=True, fstab=fstab
    )

    sr._ensure_swap()

    assert fstab_path.read_text() == fstab


@pytest.mark.parametrize(
    "existing_line",
    [
        f"# {staticreports.SWAP_FSTAB_ENTRY}",
        "/swapfile.swp.old none swap sw 0 0",
        "/swapfile.swp none swap defaults 0 0",
    ],
    ids=["commented", "lookalike-path", "different-options"],
)
def test_ensure_swap_appends_fstab_entry_when_no_exact_line_exists(
    monkeypatch, tmp_path, existing_line
):
    """Any line that is not the exact swap entry must not suppress appending it."""
    fstab = existing_line + "\n"
    sr, fstab_path, commands, chmods = _setup_ensure_swap(
        monkeypatch, tmp_path, swapfile_exists=True, active=True, fstab=fstab
    )

    sr._ensure_swap()

    assert fstab_path.read_text() == fstab + staticreports.SWAP_FSTAB_ENTRY + "\n"


def test_install_ensures_swap(monkeypatch):
    monkeypatch.setattr(staticreports.StaticReports, "_install_packages", lambda self: None)
    monkeypatch.setattr(
        staticreports.StaticReports, "_configure_unattended_upgrades", lambda self: None
    )
    ensured = []
    monkeypatch.setattr(
        staticreports.StaticReports, "_ensure_swap", lambda self: ensured.append(True)
    )
    monkeypatch.setattr(staticreports.os, "makedirs", lambda dir_path, exist_ok=True: None)
    monkeypatch.setattr(staticreports.shutil, "chown", lambda path, u, g: None)
    monkeypatch.setattr(staticreports.shutil, "copy", lambda src, dst: None)
    monkeypatch.setattr(staticreports.Path, "unlink", lambda self, missing_ok=True: None)
    monkeypatch.setattr(staticreports, "run", Mock())
    sr = staticreports.StaticReports()

    sr.install()

    assert ensured == [True]
