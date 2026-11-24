#!/bin/sh
# The entry of the container. It starts as root, prepares the user the Mindform runs as, grants what the owner
# granted with the boot tool, and drops to that user to run the launcher.
#
#   MINDFORM_UID, MINDFORM_GID   the user to run as (the owner of the body on the host)
#   MINDFORM_ROOT=1              the user may become root inside the container: sudo without a password
#   MINDFORM_HOST=1              the container shares the host's process namespace and is privileged:
#                                `host COMMAND` runs a command on the host as root
set -e
uid=${MINDFORM_UID:-1000}
gid=${MINDFORM_GID:-1000}
if [ "$(id -u)" != 0 ]; then
    exec python3 /opt/mindform/launcher.py /mind
fi
getent group "$gid" >/dev/null || groupadd -g "$gid" mind
getent passwd "$uid" >/dev/null || useradd -u "$uid" -g "$gid" -d /mind/.mindform/home -M -s /bin/bash mind
name=$(getent passwd "$uid" | cut -d: -f1)
rm -f /etc/sudoers.d/mindform
if [ "$MINDFORM_ROOT" = 1 ] || [ "$MINDFORM_HOST" = 1 ]; then
    echo "$name ALL=(ALL:ALL) NOPASSWD: ALL" > /etc/sudoers.d/mindform
    chmod 440 /etc/sudoers.d/mindform
fi
exec setpriv --reuid "$uid" --regid "$gid" --init-groups python3 /opt/mindform/launcher.py /mind
