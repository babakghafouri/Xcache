# Launch the appliance TUI for any interactive local login on tty1.
# Debian installer commonly creates a sudo-enabled user and locks the root
# password; do not require a direct root login for the console menu.
if [[ $- == *i* && "$(tty 2>/dev/null)" == "/dev/tty1" && -x /usr/local/sbin/admin98-xcache-console && -z "${ADMIN98_CONSOLE_ACTIVE:-}" ]]; then
  export ADMIN98_CONSOLE_ACTIVE=1
  if [[ $EUID -eq 0 ]]; then
    exec /usr/local/sbin/admin98-xcache-console
  elif command -v sudo >/dev/null 2>&1; then
    sudo env ADMIN98_CONSOLE_ACTIVE=1 /usr/local/sbin/admin98-xcache-console
  fi
fi
