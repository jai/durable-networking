#!/bin/sh
# satmux.service's ExecStart. The PSK arrives as a systemd credential and goes to satmux.py through the
# environment (upstream reads SATMUX_PSK), never on the command line.
set -eu
SATMUX_PSK=$(cat "$CREDENTIALS_DIRECTORY/psk")
export SATMUX_PSK
# Use Python 3.11 instead of AL2023's default Python 3.9: CPython 3.9's _SSLProtocolTransport.resume_reading()
# raises AttributeError ('NoneType' object has no attribute 'resume_reading') on fast >128 KB TLS responses, causing
# satmux.py to truncate 200 streams mid-body and append "502 Mux Fetch Error". Python 3.11's SSLProtocol rewrite fixes it.
exec /usr/bin/python3.11 -I /opt/satmux/satmux.py server --host 0.0.0.0 --port "$SATMUX_PORT"
