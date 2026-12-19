# Launch the appliance TUI only for an interactive root login on the physical VM console.
if [[ $- == *i* && $EUID -eq 0 && "$(tty 2>/dev/null)" == "/dev/tty1" && -x /usr/local/sbin/admin98-xcache-console && -z "${ADMIN98_CONSOLE_ACTIVE:-}" ]]; then
  export ADMIN98_CONSOLE_ACTIVE=1
  exec /usr/local/sbin/admin98-xcache-console
fi
