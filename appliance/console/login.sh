# Managed XCache Console login hook. Not a forced shell or SSH command.
# An administrator may set XCACHE_NO_TUI=1 to bypass a launch.
if [ -n "${BASH_VERSION:-}" ] && [ -n "${SSH_TTY:-}" ] &&
   [ -z "${SSH_ORIGINAL_COMMAND:-}" ] && [ -t 0 ] && [ -t 1 ] &&
   [ "${TERM:-dumb}" != dumb ] && [ "${XCACHE_NO_TUI:-0}" != 1 ] &&
   [ -z "${XCACHE_CONSOLE_SEEN:-}" ] && [ -x /usr/local/sbin/xcache-console ]; then
    case "$-" in
        *i*)
            if /usr/bin/grep -Fxq -- "$(/usr/bin/id -un)" /etc/xcache-console/login-users 2>/dev/null; then
                export XCACHE_CONSOLE_SEEN=1
                /usr/local/sbin/xcache-console || :
            fi
            ;;
    esac
fi
