#!/usr/bin/env bash
# Install llm-routing-proxy as a systemd service.
# Run as root or with sudo.
set -euo pipefail

SERVICE_NAME="llm-routing-proxy"
INSTALL_DIR="/opt/llm-routing-proxy"
CONFIG_DIR="/etc/llm-routing-proxy"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: This script must be run as root (or with sudo)" >&2
    exit 1
fi

# Create service user if it doesn't exist
if ! id -u llm-proxy &>/dev/null; then
    echo "Creating llm-proxy user..."
    useradd --system --no-create-home --shell /usr/sbin/nologin llm-proxy
fi

# Create config directory
mkdir -p "$CONFIG_DIR"

# Copy env example if no env file exists yet
if [ ! -f "$CONFIG_DIR/env" ]; then
    cp "$PROJECT_DIR/deploy/llm-routing-proxy.env.example" "$CONFIG_DIR/env"
    chmod 600 "$CONFIG_DIR/env"
    chown llm-proxy:llm-proxy "$CONFIG_DIR/env"
    echo "Created $CONFIG_DIR/env from example — edit it with real secrets before starting."
else
    echo "$CONFIG_DIR/env already exists — not overwriting."
fi

# Install service file
if [ -f "$SERVICE_FILE" ]; then
    echo "Service file already exists at $SERVICE_FILE — overwriting."
fi
cp "$PROJECT_DIR/deploy/llm-routing-proxy.service" "$SERVICE_FILE"
chmod 644 "$SERVICE_FILE"

# Ensure install directory is owned properly
if [ -d "$INSTALL_DIR" ]; then
    chown -R llm-proxy:llm-proxy "$INSTALL_DIR"
fi

# Reload systemd and enable the service
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"

echo ""
echo "Service installed and enabled."
echo "Next steps:"
echo "  1. Edit $CONFIG_DIR/env with real secrets"
echo "  2. Ensure $INSTALL_DIR exists with the app and .venv"
echo "  3. Run: systemctl start $SERVICE_NAME"
echo "  4. Check: systemctl status $SERVICE_NAME"
