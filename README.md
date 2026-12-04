# Ubuntu Static Reports Operator


**Ubuntu Static Reports Operator** is a [charm](https://juju.is/charms-architecture)
for building and presenting various static reports for Ubuntu. Fetching those
live from launchpad API or similar sources every time would be too stressful
and therefore are done on a regular schedule with the reports then being made
available on the web.

This reposistory contains the code for the charm, the applications are coming
from various sources depending on the respective service. The systemd unit
definitions are the source of truth for report schedules, dependencies, and
runtime limits.

## List of covered services

* update-sync-blocklist
  * TL;DR: git checkout and serve as html avoiding pressure on the cgit frontend
  * Unit definitions: [timer](src/systemd/update-sync-blocklist.timer) and [service](src/systemd/update-sync-blocklist.service)
  * Execution time: <30 seconds (2h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-scripts/tree/update-sync-blocklist
  * Data: Maintained in git at https://git.launchpad.net/~ubuntu-archive/+git/sync-blocklist/tree/sync-blocklist.txt
  * Old location: https://ubuntu-archive-team.ubuntu.com/sync-blocklist.txt
  * New location: https://static-reports.ubuntu.com/sync-blocklist.txt

* update-seeds
  * TL;DR: conversion of git branches about the seeds into directories, avoids pressure on the git servers
  * Unit definitions: [timer](src/systemd/update-seeds.timer) and [service](src/systemd/update-seeds.service)
  * Execution time: highly variable on the first cold clone and can exceed 30
    minutes when Launchpad is slow; later runs usually take about 1 minute
    (2h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-scripts/tree/update-seeds
  * Data: Maintained in git at `https://git.launchpad.net/~$team/ubuntu-seeds/+git/${dist%.*}`
  * Old location: https://ubuntu-archive-team.ubuntu.com/seeds/
  * New location: https://static-reports.ubuntu.com/seeds/

* package-subscribers
  * TL;DR: convert LP API information about package subscribers to json for faster consumption by other tools
  * Unit definitions: [timer](src/systemd/package-subscribers.timer) and [service](src/systemd/package-subscribers.service)
  * Execution time: ~3 min (2h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-tools/tree/package-subscribers
  * Data: Structural subscriptions in Launchpad of registered teams to source packages
  * Old location: https://ubuntu-archive-team.ubuntu.com/package-team-mapping.json
  * New location: https://static-reports.ubuntu.com/package-team-mapping.json

* permissions-report
  * TL;DR: Convert LP API data into a report about package upload ACLs
  * Unit definitions: [timer](src/systemd/permissions-report.timer) and [service](src/systemd/permissions-report.service)
  * Execution time: ~10 minutes (2h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-tools/tree/permissions-report 
  * Data: Per Package ACLs stored in Launchpad
  * Old location: https://ubuntu-archive-team.ubuntu.com/archive-permissions/
  * New location: https://static-reports.ubuntu.com/archive-permissions/

* packageset-report
  * TL;DR: Convert LP API data into a report about package sets as used for upload permissions
  * Unit definitions: [timer](src/systemd/packageset-report.timer) and [service](src/systemd/packageset-report.service)
  * Execution time: ~10 minutes (2h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-tools/tree/packageset-report
  * Data: Package Set information stored in Launchpad
  * Old location: https://ubuntu-archive-team.ubuntu.com/packagesets/
  * New location: https://static-reports.ubuntu.com/packagesets/

* update-bugpatterns
  * TL;DR: git checkout and serve as XML avoiding pressure on the cgit frontend
  * Unit definitions: [timer](src/systemd/update-bugpatterns.timer) and [service](src/systemd/update-bugpatterns.service)
  * Execution time: <30 seconds (2h timeout)
  * Code: included in this charm
  * Data: Maintained in git at https://git.launchpad.net/~ubuntu-bugcontrol/apport/+git/ubuntu-bugpatterns
  * Old location: https://ubuntu-archive-team.ubuntu.com/bugpatterns/bugpatterns.xml
  * New location: https://static-reports.ubuntu.com/bugpatterns/bugpatterns.xml

* sru-report
  * TL;DR: generate the Pending Ubuntu SRU report
  * Unit definitions: [timer](src/systemd/sru-report.timer) and [service](src/systemd/sru-report.service)
  * Execution time: up to several hours (8h timeout)
  * Code: https://git.launchpad.net/ubuntu-archive-tools/tree/sru-report
  * Data: Pending SRUs in the `-proposed` pockets for all stable releases of Ubuntu
  * Old location: https://ubuntu-archive-team.ubuntu.com/pending-sru.html
  * New location: https://static-reports.ubuntu.com/pending-sru/pending-sru.html

* update-archive-mirror
  * TL;DR: Build and atomically publish one consistent archive-index snapshot that other services (update-germinate, NBS) share as a single source of truth
  * Unit definitions: [timer](src/systemd/update-archive-mirror.timer) and [service](src/systemd/update-archive-mirror.service)
  * Execution time: seconds when nothing changed; under a minute for a full rsync (2h timeout)
  * Code: `update-archive-mirror`
  * Data: A local rsync mirror of the archive indices (the `dists` tree) from the archive (configurable via `rsync_archive_source`)
  * Re-used internally by update-germinate (and potentially NBS); not exposed directly via nginx

* update-germinate
  * TL;DR: Germinate the current archive-mirror snapshot against the published seeds, publishing the combined archive+germinate result for other services to consume
  * Unit definition: [service](src/systemd/update-germinate.service)
  * Execution time: 30 minutes to an hour when the snapshot changed, seconds otherwise (2h timeout)
  * Code: wrapper `update-germinate` is included in this charm; the germinate tool itself comes from https://git.launchpad.net/ubuntu-archive-tools
  * Data: Current archive indices (from update-archive-mirror) and seeds (from update-seeds)
  * Old location: https://ubuntu-archive-team.ubuntu.com/germinate-output/
  * New location: https://static-reports.ubuntu.com/germinate/
  * Published views (hardlinked, so one set of data with several layouts):
    * `germinate/flavours/<flavour>/<series>/<pocket>/` — the canonical per-flavour/series/pocket tree
    * `germinate/flat/<pocket>/` — every flavour's files for one pocket in a single directory, consumed by the mismatch reports
    * `germinate/germinate-output/<pocket>/<flavour>.<series>/` — the old archive-team site layout with legacy filenames; `/germinate-output/<flavour>.<series>/<file>` redirects here file-for-file
    * `germinate/archive/ubuntu/` and `germinate/STAMP` — the hardlinked archive indices and provenance stamp

* update-mismatches
  * TL;DR: Generate the archive override mismatch reports (architecture, component, pocket, priority)
  * Unit definition: [service](src/systemd/update-mismatches.service)
  * Execution time: usually <=15 minutes (2h timeout)
  * Code: wrapper `update-mismatches` is included in this charm; the mismatch reports themselves come from https://git.launchpad.net/ubuntu-archive-tools
  * Data: Current germinate snapshot (which already includes the archive indices)
  * Credentials: none; Launchpad queries are anonymous
  * Old location: https://ubuntu-archive-team.ubuntu.com/ \*-mismatches.\*
  * New location: https://static-reports.ubuntu.com/mismatches/

* seeded-in-ubuntu-indexer
  * TL;DR: Generate the indexes for the `seeded-in-ubuntu` command in `ubuntu-dev-tools`.
  * Unit definition: [service](src/systemd/seeded-in-ubuntu-indexer.service)
  * Execution time: <1 min (2h timeout)
  * Code: the whole script is included in this charm and doesn't depend on any external code
  * Data: Current germinate snapshot
  * Old location: http://qa.ubuntuwire.org/ubuntu-seeded-packages/seeded.json.gz
  * New location: https://static-reports.ubuntu.com/seeded-in-ubuntu/\*.json.gz
  * Resource consumption:
    * CPU: Less than 15 seconds on one single core
    * RAM: systemd reports a less than 400MB memory peak
    * Disk: about 0.5MB for each index, one index per series+arch combination

* update-nbs
  * TL;DR: Generate the NBS ("Not Built from Source") report of binary packages still published in the archive whose source no longer builds them
  * Unit definition: [service](src/systemd/update-nbs.service)
  * Execution time: 2-4 minutes when the snapshot changed, under an hour in complex cases (2h timeout)
  * Code: wrapper `update-nbs` is included in this charm; the underlying tools (archive-cruft-check, checkrdepends, nbs-report) come from ubuntu-archive-tools
  * Data: Current archive indices (from update-archive-mirror)
  * Old location: https://ubuntu-archive-team.ubuntu.com/nbs.html
  * New location: https://static-reports.ubuntu.com/nbs/nbs.html

## Basic usage

Assuming you have access to a bootstrapped [Juju](https://juju.is) controller, you can deploy the charm with (For details on local manual debug see [CONTRIBUTING.md](CONTRIBUTING.md)):

```bash
❯ juju deploy ubuntu-static-reports
```

Once the charm is deployed, you can check the status with Juju status:

```bash
❯ $ juju status
Model        Controller  Cloud/Region         Version  SLA          Timestamp
welcome-lxd  lxd         localhost/localhost  3.6.7    unsupported  13:29:50+02:00

App       Version  Status  Scale  Charm             Channel  Rev  Exposed  Message
ubuntu-static-reports           active      1  ubuntu-static-reports             0  no

Unit          Workload  Agent  Machine  Public address  Ports  Message
ubuntu-static-reports/0*  active    idle    1       10.142.46.109

Machine  State    Address        Inst id         Base          AZ  Message
1        started  10.142.46.109  juju-fd4fe1-1   ubuntu@24.04      Running
```

On first start up, the charm will install the application and install a systemd timer unit to trigger tracker updates on a regular basis.

### Swap file (OOM resilience)

Report generation can be memory hungry; to make the unit resilient against
out-of-memory kills, the charm ensures an 8G swap file at `/swapfile.swp` on
the root filesystem (the detachable charm storage must not hold swap). On
install, re-deploy and charm upgrades alike:

* if `/swapfile.swp` already exists it is kept as-is (never recreated or
  resized) and only ensured to be active,
* if it is missing it is created via `fallocate` with mode 0600, `mkswap`
  and activated,
* and `/etc/fstab` is updated (idempotently) so the swap file also survives
  reboots.

If setting up or activating the swap file fails (e.g. not enough space on
the root disk) the unit goes into blocked state.

To run one report, use the targeted Juju [action](https://documentation.ubuntu.com/juju/3.6/howto/manage-actions/):

```bash
❯ juju run ubuntu-static-reports/0 run-report service=update-seeds
```

To pull the latest `ubuntu-archive-tools` into the checkout the reports run
from, use the `update-archive-tools` action. It starts a systemd oneshot and
returns at once; the pull takes an exclusive lock, so running reports finish
first and reports that start during the pull wait for it:

```bash
❯ juju run ubuntu-static-reports/0 update-archive-tools
```

See [Updating the checkout](docs/operations.md#updating-the-ubuntu-archive-tools-checkout)
for how to tell when the update has landed.

For long-running reports, use `juju run --background`. The action refuses to
interrupt an active service unless `restart=true` is explicitly supplied. See
[Targeted recovery with `run-report`](docs/operations.md#targeted-recovery-with-run-report)
for details and migration from the removed `refresh` action.

## Checking a live worker node

For a consolidated read-only health check, use `static-reports-diagnose` on the
unit. It checks all reports and local nginx by default, supports
`--service <name>` and `--format json`, and documents its output and exit codes
in [Operating Ubuntu Static Reports](docs/operations.md). The same check is
available as a Juju action:

```bash
juju run ubuntu-static-reports/0 static-reports-diagnose
juju run ubuntu-static-reports/0 static-reports-diagnose service=update-nbs
```

`juju status` also summarizes persistent workload-health problems and points to
that action. See [Automatic health in `juju status`](docs/operations.md#automatic-health-in-juju-status)
for the two-sample anti-flapping behavior and Juju 3.6/4 compatibility.

The periodic hook also publishes the latest JSON and text snapshots at
`/health/health.json` and `/health/health.txt`, and retains older complete
snapshots under `/health/snapshots/`. See
[Published health snapshots](docs/operations.md#published-health-snapshots)
for the deduplication and 5 MiB retention rules.

The underlying services and timers can also be inspected directly with
`systemctl` and `journalctl`.

```bash
❯ systemctl list-timers --all \
    package-subscribers.timer packageset-report.timer permissions-report.timer \
    sru-report.timer update-archive-mirror.timer update-bugpatterns.timer \
    update-seeds.timer update-sync-blocklist.timer
```

Since the report execution is wrapped into systemd services, one can also use
`systemctl status` as well as `journalctl -eu` to assess state and debug if
necessary.

```bash
❯ journalctl -eu update-sync-blocklist
```

```bash
❯ systemctl status update-sync-blocklist.service
```

## Future COS integration

The [COS integration handover](handover-and-plan-for-cos.md) describes how the
same health document can feed a cached loopback exporter and the OpenTelemetry
Collector without duplicating the health rules or requiring COS for local use.

## Testing

For information on running tests and development workflows, see the [contribution guide](CONTRIBUTING.md).

## Contribute to Ubuntu Static Reports Operator

Ubuntu Static Reports Operator is open source and part of the Canonical family. We would love your help.

If you're interested, start with the [contribution guide](CONTRIBUTING.md).

## License and copyright

Ubuntu Static Reports Operator is released under the [GPL-3.0 license](LICENSE).
