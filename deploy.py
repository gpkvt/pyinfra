# pylint: disable=line-too-long, undefined-variable

"""
Configure and execute local infrastructure provisioning tasks using pyinfra.

Task execution: Core tasks are always included:
    - apt
    - hosts
    - scripts
    - mc
    - git

Optional tasks are included depending on available software,
host configuration, and configured secrets.
"""

import os

from pyinfra import host, local

from common import initialize
from tasks.docker_config import resolve_docker_config

# Select only explicitly supported independent entrypoints. Full deployment is unchanged.
SELECTABLE_TASKS = frozenset((
    "tasks/hosts.py",
    "tasks/system.py",
    "tasks/fonts.py",
    "tasks/mc.py",
    "tasks/scripts.py",
    "tasks/cron.py",
    "tasks/flatpak.py",
    "tasks/ssh_config.py",
    "tasks/zsh.py",
    "tasks/tmux.py",
    "tasks/powerline.py",
    "tasks/apparmor.py",
    "tasks/mullvad_extensions.py",
    "tasks/vscodium.py",
    "tasks/proton.py",
    "tasks/apt.py",
    "tasks/sudo.py",
    "tasks/ssh_keys.py",
    "tasks/git.py",
    "tasks/workstation/backup.py",
    "tasks/workstation/power.py",
    "tasks/workstation/hardware.py",
    "tasks/workstation/storage.py",
    "tasks/workstation/peripherals.py",
    "tasks/workstation/desktop.py",
    "tasks/workstation/maintenance.py",
    "tasks/workstation/limusic.py",
    "tasks/workstation/cosmic/deploy.py",
    "tasks/docker/miniflux.py",
    "tasks/docker/huginn.py",
    "tasks/docker/timetagger.py",
    "tasks/docker/grav.py",
    "tasks/docker/forgejo.py",
    "tasks/docker/adguard_home.py",
    "tasks/docker/portainer.py",
    "tasks/docker/tasmoadmin.py",
    "tasks/docker/wallabag.py",
    "tasks/docker/vaultwarden.py",
    "tasks/docker/nocodb.py",
    "tasks/docker/linkwarden.py",
    "tasks/docker/homepage.py",
    "tasks/docker/appflowy.py",
    "tasks/docker/paperless.py",
    "tasks/docker/firefly-iii.py",
    "tasks/docker/snipe-it.py",
    "tasks/docker/wg-easy.py",
    "tasks/docker/mdmesh.py",
))
selection = os.environ.get("PYINFRA_TOOLKIT_TASKS")
selected_tasks = set(selection.split(",")) if selection is not None else None
if selected_tasks is not None and not selected_tasks <= SELECTABLE_TASKS:
    raise ValueError("Unsupported partial deployment task")


def include_selected(path):
    """Preserve the normal configuration gates and order for selected tasks."""
    if selected_tasks is None or path in selected_tasks:
        local.include(path)
    elif path in ("tasks/docker.py", "tasks/docker_sablier.py", "tasks/docker_container.py"):
        if any(task.startswith("tasks/docker/") for task in selected_tasks):
            local.include(path)


initialize(host, check_flatpak=True)
local_network_cidr = host.data.get("local_network_cidr")
wireguard_interface = host.data.get("wireguard_interface")

# Tasks
include_selected("tasks/apt.py")
include_selected("tasks/hosts.py")
include_selected("tasks/sudo.py")
include_selected("tasks/system.py")
include_selected("tasks/ssh_keys.py")
include_selected("tasks/git.py")
include_selected("tasks/fonts.py")
include_selected("tasks/scripts.py")
include_selected("tasks/mc.py")

if host.data.get("cron_jobs"):
    include_selected("tasks/cron.py")

if flatpak:
    include_selected("tasks/flatpak.py")

if host.data.ssh_config:
    include_selected("tasks/ssh_config.py")

if (
    host.data.get("wireguard_config")
    and secrets.get("wireguard")
    and host.data.get("wireguard_enabled", True)
):
    include_selected("tasks/wireguard.py")

if (
    local_network_cidr
    and wireguard_interface
    and host.data.get("vpn_enabled", True)
):
    include_selected("tasks/vpn.py")

syncthing_config = host.data.get("syncthing", {})
if syncthing_config and syncthing_config.get("enabled", True):
    include_selected("tasks/syncthing.py")

if host.data.get("zsh"):
    include_selected("tasks/zsh.py")

if host.data.get("tmux"):
    include_selected("tasks/tmux.py")

if host.data.get("powerline"):
    include_selected("tasks/powerline.py")

samba_config = host.data.get("samba", {})
if samba_config and samba_config.get("enabled", False):
    include_selected("tasks/samba.py")

ufw_config = host.data.get("ufw", {})
if ufw_config and ufw_config.get("enabled", True):
    include_selected("tasks/ufw.py")

if host.data.get("docker"):
    include_selected("tasks/docker.py")
    # Sablier must be available before app containers are created for on-demand
    # startup. The battery saver is mutually exclusive with Sablier.
    if host.data.get("docker_power_monitor", True):
        include_selected("tasks/docker_power.py")
    if host.data.get("docker_sablier", {}).get("enabled", False):
        include_selected("tasks/docker_sablier.py")
    include_selected("tasks/docker_container.py")

if host.data.get("caddy_enabled", True):
    if resolve_docker_config(host.data)[2] and not host.data.get("docker"):
        include_selected("tasks/docker.py")
    include_selected("tasks/caddy.py")

# Reconcile retired Docker services even if the last configured key was removed.
include_selected("tasks/docker_cleanup.py")

if host.data.get("apparmor_profiles") and host.data.get("apparmor_enabled", True):
    include_selected("tasks/apparmor.py")

if (host.data.get("mullvad_extensions") or host.data.get("mullvad_browser_prefs")) and host.data.get("mullvad_browser_enabled", True):
    include_selected("tasks/mullvad_extensions.py")

if host.data.get("vscodium") and host.data.get("vscodium_enabled", True):
    include_selected("tasks/vscodium.py")

if host.data.get("proton"):
    include_selected("tasks/proton.py")

# Optional workstation features. All are disabled unless explicitly enabled
# in group_data/workstation.py.
workstation = host.data.get("workstation", {})
for feature, task in (
    ("backup", "backup.py"),
    ("power", "power.py"),
    ("hardware", "hardware.py"),
    ("storage", "storage.py"),
    ("peripherals", "peripherals.py"),
    ("desktop", "desktop.py"),
    ("maintenance", "maintenance.py"),
    ("limusic", "limusic.py"),
    ("cosmic", "cosmic/deploy.py"),
):
    if workstation.get(feature, {}).get("enabled", False):
        include_selected(f"tasks/workstation/{task}")
