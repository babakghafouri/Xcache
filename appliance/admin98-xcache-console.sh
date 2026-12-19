#!/usr/bin/env bash
set -Eeuo pipefail
APP="Admin98 XCache Appliance"
MOUNT="/mnt/lancache"
[[ $EUID -eq 0 ]] || { echo "Run as root"; exit 1; }
command -v whiptail >/dev/null || { echo "Install whiptail"; exit 1; }
msg(){ whiptail --title "$APP" --msgbox "$1" 20 78; }
yes(){ whiptail --title "$APP" --yesno "$1" 12 78; }
menu(){ local prompt="$1"; shift; whiptail --title "$APP" --menu "$prompt" 22 78 12 "$@" 3>&1 1>&2 2>&3; }
info(){
  printf 'Version: %s\nIP: %s\nSystem disk: %s\nRAM: %s\nCPU: %s\nCache: %s\n' \
  "$(cat /opt/admin98-xcache/VERSION 2>/dev/null || echo Debian 13)" \
  "$(hostname -I | xargs)" "$(df -h / | awk 'NR==2{print $3 " / " $2}')" \
  "$(free -h | awk '/^Mem:/{print $3 " / " $2}')" "$(nproc)" \
  "$(mountpoint -q "$MOUNT" && echo mounted || echo not mounted)"
}
network(){
  systemctl is-active --quiet NetworkManager || { msg "NetworkManager is not active. No network changes made."; return; }
  local con action addr gw dns
  con="$(nmcli -t -f NAME con show --active | head -1)"
  [[ -n "$con" ]] || { msg "No active NetworkManager connection."; return; }
  action="$(menu "Active profile: $con" 1 "Set static IPv4" 2 "Return to DHCP" 3 "Show network status" 4 "Back")" || return
  case "$action" in
    1)
      addr="$(whiptail --inputbox "IPv4/CIDR (e.g. 192.0.2.10/24)" 10 70 3>&1 1>&2 2>&3)" || return
      gw="$(whiptail --inputbox "Gateway IPv4" 10 70 3>&1 1>&2 2>&3)" || return
      dns="$(whiptail --inputbox "DNS servers (space separated)" 10 70 "1.1.1.1 8.8.8.8" 3>&1 1>&2 2>&3)" || return
      [[ "$addr" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ && "$gw" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || { msg "Invalid IPv4/CIDR or gateway."; return; }
      yes "Apply static settings to $con?\n$addr via $gw\nDNS: $dns\nRemote access may disconnect." || return
      mkdir -p /root/admin98-network-backups
      nmcli -f all con show "$con" > "/root/admin98-network-backups/$(date +%F-%H%M%S).txt"
      nmcli con mod "$con" ipv4.method manual ipv4.addresses "$addr" ipv4.gateway "$gw" ipv4.dns "$dns"
      nmcli con up "$con" || msg "Activation failed. Restore settings from local console."
      ;;
    2) yes "Reset $con to DHCP? Remote access may disconnect." || return
       nmcli con mod "$con" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns ""
       nmcli con up "$con" || msg "DHCP activation failed." ;;
    3) msg "$(ip -brief address; echo; ip route; echo; resolvectl status 2>/dev/null | head -35)" ;;
  esac
}
storage(){
  local action dev fs uuid
  action="$(menu "Cache volume: $MOUNT" 1 "List disks and filesystems" 2 "Mount existing formatted partition" 3 "Unmount cache volume" 4 "Back")" || return
  case "$action" in
    1) msg "$(lsblk -o NAME,SIZE,TYPE,FSTYPE,UUID,MOUNTPOINTS; echo; df -hT)" ;;
    2)
      mountpoint -q "$MOUNT" && { msg "$MOUNT already mounted."; return; }
      local -a opts=()
      while read -r dev fs uuid; do [[ -n "$fs" && "$fs" != swap ]] && opts+=("$dev" "$fs UUID:$uuid"); done < <(lsblk -lnpo NAME,FSTYPE,UUID)
      (("\${#opts[@]}")) || { msg "No formatted partitions found. This tool never formats disks."; return; }
      dev="$(whiptail --title "$APP" --menu "Choose an existing filesystem; no formatting occurs." 20 78 10 "\${opts[@]}" 3>&1 1>&2 2>&3)" || return
      fs="$(blkid -o value -s TYPE "$dev")"; uuid="$(blkid -o value -s UUID "$dev")"
      [[ -n "$fs" && -n "$uuid" ]] || { msg "Cannot verify filesystem."; return; }
      yes "Mount $dev ($fs) at $MOUNT? No data will be erased." || return
      mkdir -p "$MOUNT"
      grep -q "UUID=$uuid " /etc/fstab || echo "UUID=$uuid $MOUNT $fs defaults,nofail,x-systemd.device-timeout=10 0 2" >> /etc/fstab
      mount "$MOUNT" && msg "Mounted successfully." ;;
    3) yes "Unmount $MOUNT? Stop cache services first." && umount "$MOUNT" && msg "Unmounted." ;;
  esac
}
services(){
  local a
  a="$(menu "Service operations" 1 "Start XCache stack" 2 "Restart XCache stack" 3 "Stop XCache stack" 4 "Show Docker containers" 5 "Restart Docker" 6 "Back")" || return
  case "$a" in
    1) systemctl start admin98-xcache-stack.service; msg "Start requested." ;;
    2) systemctl restart admin98-xcache-stack.service; msg "Restart requested." ;;
    3) yes "Stop Lancache, XCC and Analytics containers?" && { docker compose -p lancache --project-directory /opt/lancache down; docker compose --project-directory /opt/lancache-manager down; docker compose --project-directory /opt/xcache/analytics down; msg "Containers stopped."; } ;;
    4) msg "$(docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}')" ;;
    5) yes "Restart Docker daemon? Containers may briefly disconnect." && systemctl restart docker ;;
  esac
}
logs(){
  local a
  a="$(menu "Recent logs" 1 "Lancache" 2 "XCC Manager" 3 "Analytics" 4 "System errors" 5 "Installer log" 6 "Back")" || return
  case "$a" in
    1) docker logs --tail 150 lancache 2>&1 | less -R ;;
    2) docker ps --format '{{.Names}}' | grep -m1 manager | xargs -r docker logs --tail 150 2>&1 | less -R ;;
    3) journalctl -u admin98-xcache-stack.service -n 150 --no-pager | less -R ;;
    4) journalctl -p err -n 150 --no-pager | less -R ;;
    5) less -R /var/log/admin98-xcache-install.log ;;
  esac
}
diagnostics(){
  local f=/tmp/admin98-xcache-diagnostics.txt
  { date -Is; echo "=== OS ==="; cat /etc/os-release; echo "=== CPU/RAM ==="; uptime; free -h; lscpu | head -25
    echo "=== DISKS ==="; lsblk -o NAME,SIZE,TYPE,FSTYPE,UUID,MOUNTPOINTS; df -hT
    echo "=== NETWORK ==="; ip -brief address; ip route; ss -s
    echo "=== DOCKER ==="; docker ps -a; docker stats --no-stream 2>&1
    echo "=== FAILED UNITS ==="; systemctl --failed --no-pager
    echo "=== ERRORS ==="; journalctl -p err -n 100 --no-pager; } > "$f"
  less -R "$f"
}
backup(){
  local f="/root/admin98-xcache-backup-$(date +%F-%H%M%S).tar.gz"
  yes "Create a root-only backup of configuration and secrets at $f?" || return
  tar -czf "$f" /etc/fstab /etc/sysctl.d/99-admin98-xcache.conf /opt/admin98-xcache /opt/lancache /opt/lancache-manager /opt/xcache/analytics/.env /root/admin98-xcache-credentials.txt 2>/dev/null || true
  chmod 600 "$f"; msg "Backup created: $f\nContains secrets; store securely."
}
update(){
  yes "Update Debian packages now? Schedule maintenance; this does not update Docker images." || return
  DEBIAN_FRONTEND=noninteractive apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y
  msg "OS package update finished."
}
while true; do
  choice="$(menu "$(info)" 1 "Network Configuration" 2 "Storage Management" 3 "Service Management" 4 "Realtime / Recent Logs" 5 "System Diagnostics" 6 "Backup Configuration" 7 "Update Appliance" 8 "Restart Services" 9 "System Reboot" 10 "System Shutdown" 11 "Refresh" 12 "Exit")" || exit 0
  case "$choice" in
    1) network ;; 2) storage ;; 3) services ;; 4) logs ;; 5) diagnostics ;; 6) backup ;; 7) update ;;
    8) yes "Restart all XCache services?" && systemctl restart admin98-xcache-stack.service ;;
    9) yes "Reboot now?" && systemctl reboot ;;
    10) yes "Shut down now?" && systemctl poweroff ;;
    11) : ;; 12) exit 0 ;;
  esac
done
