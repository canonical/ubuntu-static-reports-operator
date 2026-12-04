# Copyright 2025 Canonical
# See LICENSE file for licensing details.

"""Representation of the collection of ubuntu static reports."""

import logging
import os
import re
import shutil
import time
from pathlib import Path
from subprocess import PIPE, STDOUT, CalledProcessError, SubprocessError, run
from urllib.parse import urlparse

import charms.operator_libs_linux.v1.systemd as systemd
from charmlibs import apt, pathops
from charmlibs.apt import PackageError, PackageNotFoundError

from staticreports_health import SERVICE_NAMES

logger = logging.getLogger(__name__)


class ReportAlreadyRunningError(RuntimeError):
    """Raised when a targeted run would interrupt an active report."""


PACKAGES = [
    "distro-info",
    "germinate",
    "git",
    "graphviz",
    "nginx-light",
    "procmail",
    "python3-apt",
    "python3-debian",
    "python3-keyring",
    "python3-launchpadlib",
    "python3-yaml",
    "rsync",
    "unattended-upgrades",
]

SRV_DIRS = [
    (Path("/srv/staticreports/www"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/seeds"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/packagesets"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/archive-permissions"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/bugpatterns"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/pending-sru"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/mismatches"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/nbs"), "ubuntu", "ubuntu"),
    (Path("/srv/staticreports/www/seeded-in-ubuntu"), "ubuntu", "ubuntu"),
    (Path("/var/lib/staticreports/health"), "ubuntu", "ubuntu"),
    (Path("/usr/local/src"), None, None),
]

REPO_URLS = [
    (
        "https://git.launchpad.net/ubuntu-archive-tools",
        "main",
        Path("/usr/local/src/ubuntu-archive-tools"),
    ),
]

NGINX_SITE_CONFIG_PATH = Path("/etc/nginx/conf.d/staticreports.conf")

ROBOTS_TXT_WEB_PATH = Path("/srv/staticreports/www/robots.txt")

UNATTENDED_UPGRADES_CONFIG_PATH = Path("/etc/apt/apt.conf.d/50unattended-upgrades")

UBUNTU_STATIC_REPORT_SERVICES = list(SERVICE_NAMES)

# The oneshot that pulls the ubuntu-archive-tools checkout under an exclusive
# flock; started by the update-archive-tools action and never scheduled.
ARCHIVE_TOOLS_UPDATE_SERVICE = "update-archive-tools"

LP_OAUTH_KEY_PATH = "/home/ubuntu/.config/lp-ubuntu-archive-unprivileged-bot.oauth"

ARCHIVE_MIRROR_ENV_PATH = "/etc/staticreports/archive-mirror.env"
MISMATCHES_ENV_PATH = "/etc/staticreports/mismatches.env"
SEEDED_IN_UBUNTU_INDEXER_ENV_PATH = "/etc/staticreports/seeded-in-ubuntu-indexer.env"
HEALTH_MODULE_INSTALL_PATH = "/usr/lib/python3/dist-packages/staticreports_health.py"
GERMINATE_BACKPORT_PATCH = Path(
    "/usr/local/share/staticreports/germinate-cross-flavour-blacklist.patch"
)

# germinate's real (hardlink-friendly) storage lives under mirror_dir, next to
# the archive snapshots; this is the stable web path symlinked to its `current`.
# Each snapshot root serves the canonical flavours/<flavour>/<series>/<pocket>/
# tree, the flat/<pocket>/ and germinate-output/<pocket>/<flavour>.<series>/
# hardlink views built by update-germinate, and the archive/ indices + STAMP.
GERMINATE_WEB_PATH = Path("/srv/staticreports/www/germinate")
DEFAULT_MIRROR_DIR = "/srv/staticreports"

# Swap file used as safety net against OOM kills during report generation.
# Lives on the root filesystem (the charm storage is detachable and may be
# re-provisioned, so it must not hold swap). An existing swapfile is kept
# as-is; the charm only ensures it is active and persistent across reboots.
SWAPFILE = Path("/swapfile.swp")
SWAP_SIZE = "8G"
FSTAB_PATH = Path("/etc/fstab")
SWAP_FSTAB_ENTRY = f"{SWAPFILE} none swap sw 0 0"


def _relink(link: Path, target: str) -> None:
    """Point `link` at `target`, replacing any existing file/dir/symlink."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        if link.is_dir() and not link.is_symlink():
            shutil.rmtree(link)
        else:
            link.unlink()
    link.symlink_to(target)


class StaticReports:
    """Represent an instance running and presenting all Ubuntu static reports."""

    def __init__(self):
        logger.debug("StaticReports class init")
        self.env = os.environ.copy()
        self.proxies = {}
        juju_http_proxy = self.env.get("JUJU_CHARM_HTTP_PROXY")
        juju_https_proxy = self.env.get("JUJU_CHARM_HTTPS_PROXY")
        if juju_http_proxy:
            logger.debug("Setting HTTP_PROXY env to %s", juju_http_proxy)
            self.env["HTTP_PROXY"] = juju_http_proxy
            self.env["http_proxy"] = juju_http_proxy
            rsync_proxy = urlparse(juju_http_proxy).netloc
            logger.debug("Setting RSYNC_PROXY env to %s", rsync_proxy)
            self.env["RSYNC_PROXY"] = rsync_proxy
            self.proxies["http"] = juju_http_proxy
            self.proxies["rsync"] = rsync_proxy
        if juju_https_proxy:
            logger.debug("Setting HTTPS_PROXY env to %s", juju_https_proxy)
            self.env["HTTPS_PROXY"] = juju_https_proxy
            self.env["https_proxy"] = juju_https_proxy
            self.proxies["https"] = juju_https_proxy

    def _install_packages(self):
        """Install the required Debian packages needed."""
        try:
            apt.update()
            logger.debug("Apt index refreshed.")
        except CalledProcessError as e:
            logger.error("Failed to update package cache: %s", e)
            raise

        for package in PACKAGES:
            try:
                apt.add_package(package)
                logger.debug("Package %s installed", package)
            except PackageNotFoundError:
                logger.error("Failed to find package %s in package cache", package)
                raise
            except PackageError as e:
                logger.error("Failed to install %s: %s", package, e)
                raise

    def _configure_unattended_upgrades(self):
        """Enable unattended-upgrades, extended to the -updates pocket (not just security)."""
        try:
            run(
                ["debconf-set-selections"],
                input="unattended-upgrades unattended-upgrades/enable_auto_updates boolean true\n",
                check=True,
                text=True,
            )
            run(
                ["dpkg-reconfigure", "-f", "noninteractive", "unattended-upgrades"],
                check=True,
                stdout=PIPE,
                stderr=STDOUT,
                text=True,
            )
            logger.debug("unattended-upgrades enabled via dpkg-reconfigure")
        except (CalledProcessError, SubprocessError) as e:
            logger.error("Failed to enable unattended-upgrades: %s", e)
            raise

        try:
            config = UNATTENDED_UPGRADES_CONFIG_PATH.read_text()
            # enable updates pocket to get new distro-info and germinate versions.
            updated = re.sub(
                r'^//(?=\s*"\$\{distro_id\}:\$\{distro_codename\}-updates";)',
                "  ",
                config,
                flags=re.MULTILINE,
            )
            if updated != config:
                UNATTENDED_UPGRADES_CONFIG_PATH.write_text(updated)
                logger.debug("Enabled -updates pocket in %s", UNATTENDED_UPGRADES_CONFIG_PATH)
        except OSError as e:
            logger.error("Failed to update %s: %s", UNATTENDED_UPGRADES_CONFIG_PATH, e)
            raise

    def setup_storage(self):
        """Create the report directory tree with ubuntu ownership.

        Idempotent; also called on storage-attached so a mounted volume does
        not shadow this tree and leave the User=ubuntu services unable to
        write their reports.
        """
        for dir_path, dir_user, dir_group in SRV_DIRS:
            try:
                os.makedirs(dir_path, exist_ok=True)
                logger.debug("Directory %s created", dir_path)
                if dir_user is not None:
                    logger.debug("Ownership of directory %s set", dir_path)
                    shutil.chown(dir_path, dir_user, dir_group)
            except OSError as e:
                logger.warning("Creating directory %s failed: %s", dir_path, e)
                raise

    def _swap_is_active(self) -> bool:
        """Return True if SWAPFILE is listed as an active swap device."""
        result = run(
            ["swapon", "--noheadings", "--show=NAME"],
            check=True,
            capture_output=True,
            text=True,
        )
        return str(SWAPFILE) in result.stdout.split()

    def _ensure_fstab_entry(self):
        """Ensure /etc/fstab contains the swapfile entry so it survives reboots.

        Idempotent: the entry is appended only when no line exactly matching
        SWAP_FSTAB_ENTRY exists yet, so the charm never duplicates its line.
        """
        fstab = FSTAB_PATH.read_text()
        if any(line == SWAP_FSTAB_ENTRY for line in fstab.splitlines()):
            logger.debug("%s already present in %s", SWAP_FSTAB_ENTRY, FSTAB_PATH)
            return

        with FSTAB_PATH.open("a", encoding="utf-8") as f:
            f.write(SWAP_FSTAB_ENTRY + "\n")
        logger.info("Appended %s to %s", SWAP_FSTAB_ENTRY, FSTAB_PATH)

    def _ensure_swap(self):
        """Ensure the swap file exists, is active, and is persistent.

        An existing swap file is never recreated, resized, or re-formatted;
        it is only activated and persisted in /etc/fstab.

        Best effort only: environments that cannot swap (containers) keep
        booting without the OOM safety net instead of failing the install.
        """
        if self._swap_is_active():
            logger.info("Swap file %s already active, keeping it as-is", SWAPFILE)
            self._ensure_fstab_entry()
            return

        created = not SWAPFILE.exists()
        try:
            if created:
                logger.info("No swap file at %s, creating %s swap", SWAPFILE, SWAP_SIZE)
                run(["fallocate", "-l", SWAP_SIZE, str(SWAPFILE)], check=True)
                os.chmod(SWAPFILE, 0o600)
                run(["mkswap", str(SWAPFILE)], check=True)
            else:
                logger.info("Swap file %s present but inactive, activating it", SWAPFILE)
            run(["swapon", str(SWAPFILE)], check=True)
        except (CalledProcessError, SubprocessError) as e:
            if created:
                SWAPFILE.unlink(missing_ok=True)
            logger.warning(
                "Swap setup failed (expected in containers), continuing without it: %s", e
            )
            return

        self._ensure_fstab_entry()

    def install(self):
        """Set up the environment required for the static reports."""
        logger.info("Install required deb packages")
        self._install_packages()

        logger.info("Install 1/6 Configuring automatic security and stable updates")
        self._configure_unattended_upgrades()

        logger.info("Install 2/6 Create the required directories")
        self.setup_storage()

        logger.info("Install 3/6 Updating repositories")
        for repo_url, repo_branch, repo_target in REPO_URLS:
            logger.debug("Handle repository %s", repo_url)
            pulling = repo_target.is_dir()
            # git.launchpad.net serves transient 504s under load; retry with
            # backoff so one blip cannot brick the install hook.
            for attempt, delay in enumerate((0, 10, 60), 1):
                if delay:
                    time.sleep(delay)
                try:
                    if pulling:
                        logger.debug("Running: git pull (cwd=%s)", repo_target)
                        run(
                            ["git", "pull"],
                            cwd=repo_target,
                            check=True,
                            env=self.env,
                            stdout=PIPE,
                            stderr=STDOUT,
                            text=True,
                            timeout=300,
                        )
                    else:
                        logger.debug(
                            "Running: git clone -b %s %s %s", repo_branch, repo_url, repo_target
                        )
                        run(
                            [
                                "git",
                                "clone",
                                "-b",
                                repo_branch,
                                repo_url,
                                str(repo_target),
                            ],
                            check=True,
                            env=self.env,
                            stdout=PIPE,
                            stderr=STDOUT,
                            text=True,
                            timeout=300,
                        )
                    break
                except (CalledProcessError, SubprocessError, FileNotFoundError) as e:
                    logger.warning(
                        "Git handling %s failed (attempt %d/3): %s", repo_url, attempt, e
                    )
                    if attempt == 3:
                        raise

        logger.info("Install 4/6 Installing App and Config files")
        try:
            # TODO: Remove this backport payload, helper and pre-start invocation
            # once LP: #2173572 is fixed in Ubuntu's germinate for this base.
            os.makedirs(GERMINATE_BACKPORT_PATCH.parent, exist_ok=True)
            shutil.copy(
                "src/patches/germinate-cross-flavour-blacklist.patch",
                GERMINATE_BACKPORT_PATCH,
            )
            shutil.copy("src/script/apply-germinate-backport", "/usr/bin")
            # lp_series.py must be in place before the scripts that import it.
            shutil.copy("src/script/lp_series.py", "/usr/bin")
            shutil.copy("src/staticreports_health.py", HEALTH_MODULE_INSTALL_PATH)
            shutil.copy("src/script/static-reports-diagnose", "/usr/bin")
            shutil.copy("src/script/update-bugpatterns", "/usr/bin")
            shutil.copy("src/script/update-sync-blocklist", "/usr/bin")
            shutil.copy("src/script/update-seeds", "/usr/bin")
            shutil.copy("src/script/sru-report", "/usr/bin")
            shutil.copy("src/script/update-archive-mirror", "/usr/bin")
            shutil.copy("src/script/germinate-ubuntu", "/usr/bin")
            shutil.copy("src/script/update-germinate", "/usr/bin")
            shutil.copy("src/script/update-mismatches", "/usr/bin")
            shutil.copy("src/script/update-nbs", "/usr/bin")
            shutil.copy("src/script/seeded-in-ubuntu-indexer", "/usr/bin")
            shutil.copy("src/script/update-checkout", "/usr/bin")
            shutil.copy("src/nginx/staticreports.conf", NGINX_SITE_CONFIG_PATH)
            shutil.copy("src/nginx/robots.txt", ROBOTS_TXT_WEB_PATH)
            shutil.chown(ROBOTS_TXT_WEB_PATH, "ubuntu", "ubuntu")
            logger.debug("App and Config files copied")
        except (OSError, shutil.Error) as e:
            logger.warning("Error copying files: %s", str(e))
            raise

        logger.info("Install 5/6 Removing default Nginx configuration")
        Path("/etc/nginx/sites-enabled/default").unlink(missing_ok=True)

        logger.info("Install 6/6 Ensuring swap file for OOM resilience")
        self._ensure_swap()

    def start(self):
        """Start all services of the Ubuntu static reports, but do not wait."""
        try:
            systemd.service_restart("nginx")
            logger.debug("Nginx service restarted")
            for service in UBUNTU_STATIC_REPORT_SERVICES:
                systemd.service_start(service + ".service", "--no-block")
                logger.debug("%s service started", service)
        except (CalledProcessError, systemd.SystemdError) as e:
            logger.error("Failed to start systemd services: %s", e)
            raise

    def configure_url(self, url: str):
        """URL is defined externally - this is a no-op for now."""
        logger.debug("configure_url: The url in use is %s", url)

    def configure_lpoauthkey(self, lp_key_data: str):
        """Create or refresh the credentials file for launchpad access.

        Args:
            lp_key_data: The private credential data.

        Returns:
            True if directory and file creation succeeded, False otherwise.
        """
        lp_key_file = pathops.LocalPath(LP_OAUTH_KEY_PATH)
        parent_dir = lp_key_file.parent
        os.makedirs(parent_dir, exist_ok=True)

        key_success = False
        try:
            lp_key_file.write_text(
                lp_key_data,
                mode=0o600,
                user="ubuntu",
                group="ubuntu",
            )
            key_success = True
        except (FileNotFoundError, NotADirectoryError) as e:
            logger.error(
                "Failed to create lp credentials entry due to directory issues: %s", str(e)
            )
        except LookupError as e:
            logger.error(
                "Failed to create lp credentials entry due to issues with root user: %s", str(e)
            )
        except PermissionError as e:
            logger.error(
                "Failed to create lp credentials entry due to permission issues: %s", str(e)
            )
        logger.debug(
            "configure_lpoauthkey: written lp oauth key (length %d) to %s",
            len(lp_key_data),
            lp_key_file,
        )
        return key_success

    def clear_lpoauthkey(self) -> bool:
        """Remove the charm-managed OAuth file without logging its contents."""
        try:
            Path(LP_OAUTH_KEY_PATH).unlink(missing_ok=True)
        except OSError as e:
            logger.error("Failed to remove Launchpad oauth token: %s", e)
            return False
        return True

    def configure_archive_mirror(
        self, archive_rsync_source: str, mirror_dir: str, ports_rsync_source: str
    ):
        """Write the archive-mirror environment overrides from charm config.

        The update-archive-mirror systemd unit reads these via EnvironmentFile, so
        updates take effect on the next run without rewriting the unit file.
        Empty values are omitted so the script falls back to its own defaults,
        except that an empty ports source explicitly disables ports mirroring.

        Also (re)points the germinate web path at <mirror_dir>/germinate/current,
        so nginx serves germinate's real (hardlink-friendly) storage under
        mirror_dir without moving it into the web root itself.
        """
        overrides = {
            "RSYNC_ARCHIVE_SOURCE": archive_rsync_source,
            "RSYNC_PORTS_SOURCE": ports_rsync_source,
            "MIRROR_DIR": mirror_dir,
        }
        content = "".join(
            f"{k}={v}\n" for k, v in overrides.items() if v or k == "RSYNC_PORTS_SOURCE"
        )
        env_file = Path(ARCHIVE_MIRROR_ENV_PATH)
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text(content, encoding="utf-8")
        logger.debug(
            "configure_archive_mirror: wrote archive-mirror configuration to %s", env_file
        )

        # update-archive-mirror.service runs as User=ubuntu, so the mirror root
        # must exist and be owned by ubuntu before that unit can mkdir under it.
        mirror_root = mirror_dir or DEFAULT_MIRROR_DIR
        try:
            os.makedirs(mirror_root, exist_ok=True)
            shutil.chown(mirror_root, "ubuntu", "ubuntu")
        except OSError as e:
            logger.warning("Creating mirror directory %s failed: %s", mirror_root, e)
            raise

        germinate_current = f"{mirror_root}/germinate/current"
        _relink(GERMINATE_WEB_PATH, germinate_current)
        logger.debug(
            "configure_archive_mirror: relinked %s to %s", GERMINATE_WEB_PATH, germinate_current
        )

    def configure_mismatches(self, mirror_dir: str):
        """Write the mismatches environment overrides derived from charm config.

        Writes ARCHIVE_ROOT so update-mismatches finds the combined
        archive+germinate snapshot published by update-germinate. Empty
        mirror_dir is omitted so the script falls back to its own default.
        """
        content = f"ARCHIVE_ROOT={mirror_dir}/germinate/current\n" if mirror_dir else ""
        env_file = Path(MISMATCHES_ENV_PATH)
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text(content, encoding="utf-8")
        logger.debug("configure_mismatches: wrote mismatches configuration to %s", env_file)

    def configure_seeded_in_ubuntu_indexer(self, mirror_dir: str):
        """Write the seeded-in-ubuntu-indexer environment overrides derived from charm config.

        Writes ARCHIVE_ROOT so seeded-in-ubuntu-indexer finds the combined
        archive+germinate snapshot published by update-germinate. Empty
        mirror_dir is omitted so the script falls back to its own default.
        """
        content = f"ARCHIVE_ROOT={mirror_dir}/germinate/current\n" if mirror_dir else ""
        env_file = Path(SEEDED_IN_UBUNTU_INDEXER_ENV_PATH)
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text(content, encoding="utf-8")
        logger.debug(
            "configure_seeded_in_ubuntu_indexer: "
            "wrote seeded-in-ubuntu-indexer configuration to %s",
            env_file,
        )

    def _report_is_active(self, unit: str) -> bool:
        """Return whether a oneshot is active, starting, or changing state."""
        result = run(
            ["systemctl", "show", unit, "--property=ActiveState", "--value"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        return result.stdout.strip() in {"active", "activating", "reloading", "deactivating"}

    def run_report(self, service: str, restart: bool = False):
        """Run one report synchronously, refusing unintended interruption."""
        if service not in UBUNTU_STATIC_REPORT_SERVICES:
            raise ValueError(f"Unknown static report service: {service}")
        unit = f"{service}.service"
        if restart:
            logger.info("Explicitly restarting %s", unit)
            systemd.service_restart(unit, "--wait")
            return
        if self._report_is_active(unit):
            raise ReportAlreadyRunningError(
                f"{unit} is already running; use restart=true to interrupt it explicitly."
            )
        logger.info("Starting %s", unit)
        systemd.service_start(unit, "--wait")

    def setup_systemd_unit(self, service):  # noqa: C901
        """Set up the requested service and timer with proxy configuration."""
        logger.debug("Setting up systemd unit for %s", service)
        systemd_unit_location = Path("/etc/systemd/system")
        systemd_unit_location.mkdir(parents=True, exist_ok=True)

        # A unit already on disk means a previous install/upgrade managed it, so it
        # may have been manually disabled since; a missing unit means it's new.
        already_present = (systemd_unit_location / f"{service}.service").exists()

        systemd_service = Path(f"src/systemd/{service}.service")
        service_content = systemd_service.read_text(encoding="utf-8")

        systemd_timer = Path(f"src/systemd/{service}.timer")
        if systemd_timer.exists():
            timer_content = systemd_timer.read_text(encoding="utf-8")
        else:
            timer_content = None

        proxy_env_vars = ""
        if "http" in self.proxies:
            proxy_env_vars += "\nEnvironment=http_proxy=" + self.proxies["http"]
            proxy_env_vars += "\nEnvironment=HTTP_PROXY=" + self.proxies["http"]
        if "https" in self.proxies:
            proxy_env_vars += "\nEnvironment=https_proxy=" + self.proxies["https"]
            proxy_env_vars += "\nEnvironment=HTTPS_PROXY=" + self.proxies["https"]
        if "rsync" in self.proxies:
            proxy_env_vars += "\nEnvironment=RSYNC_PROXY=" + self.proxies["rsync"]
        if proxy_env_vars:
            logger.debug("Appending proxy env vars to %s.service: %s", service, proxy_env_vars)

        service_content += proxy_env_vars
        (systemd_unit_location / f"{service}.service").write_text(
            service_content, encoding="utf-8"
        )
        if timer_content is not None:
            (systemd_unit_location / f"{service}.timer").write_text(
                timer_content, encoding="utf-8"
            )
        logger.debug("Systemd units for %s written to %s", service, systemd_unit_location)

        unit_name = f"{service}.timer" if timer_content is not None else f"{service}.service"
        if already_present and self._unit_is_disabled(unit_name):
            logger.debug("%s was manually disabled; leaving it disabled", unit_name)
            return

        if timer_content is not None:
            logger.debug("Enabling %s.timer", service)
            try:
                systemd.service_enable("--now", f"{service}.timer")
            except (CalledProcessError, systemd.SystemdError) as e:
                logger.error("Failed to enable %s.timer: %s", service, e)
                raise
        else:
            logger.debug("Not enabling %s.service (triggered via OnSuccess)", service)

    def _unit_is_disabled(self, unit_name: str) -> bool:
        """Return True if `unit_name` is currently disabled per `systemctl is-enabled`.

        Used only to decide whether a manually-disabled unit should be left
        alone across installs/upgrades; any other status (enabled, static,
        not-found, etc.) is treated as "not disabled" so it gets (re-)enabled.
        """
        try:
            result = run(["systemctl", "is-enabled", unit_name], capture_output=True, text=True)
        except OSError as e:
            logger.warning("Failed to query enabled state of %s: %s", unit_name, e)
            return False
        return result.stdout.strip() == "disabled"

    def setup_systemd_units(self):
        """Set up all needed systemd services and timers, then reload their definitions."""
        for service in UBUNTU_STATIC_REPORT_SERVICES:
            self.setup_systemd_unit(service)
        self.setup_systemd_unit(ARCHIVE_TOOLS_UPDATE_SERVICE)
        systemd.daemon_reload()
