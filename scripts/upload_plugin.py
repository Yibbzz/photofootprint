"""Upload a plugin zip to plugins.qgis.org (the QGIS plugin repository).

Usage: OSGEO_USERNAME=... OSGEO_PASSWORD=... python3 scripts/upload_plugin.py dist/photofootprint-0.4.0.zip

Uses the repository's XML-RPC interface (plugin.upload) with an OSGeo account. The password is read
from the environment and sent only to plugins.qgis.org over HTTPS; it is never printed.
"""

import os
import sys
import xmlrpc.client

ENDPOINT = "https://plugins.qgis.org/plugins/RPC2/"


class _Auth(xmlrpc.client.SafeTransport):
    def __init__(self, user, password):
        super().__init__()
        self._auth = (user, password)

    def send_headers(self, connection, headers):
        import base64
        token = base64.b64encode(f"{self._auth[0]}:{self._auth[1]}".encode()).decode()
        connection.putheader("Authorization", f"Basic {token}")
        super().send_headers(connection, headers)


def main(path):
    user, password = os.environ.get("OSGEO_USERNAME"), os.environ.get("OSGEO_PASSWORD")
    if not user or not password:
        print("Set OSGEO_USERNAME and OSGEO_PASSWORD.", file=sys.stderr)
        return 1
    server = xmlrpc.client.ServerProxy(ENDPOINT, transport=_Auth(user, password))
    with open(path, "rb") as fh:
        try:
            plugin_id, version_id = server.plugin.upload(xmlrpc.client.Binary(fh.read()))
        except xmlrpc.client.Fault as e:
            print(f"The repository refused the upload: {e.faultString}", file=sys.stderr)
            return 1
        except xmlrpc.client.ProtocolError as e:
            print(f"Upload failed: HTTP {e.errcode} {e.errmsg}", file=sys.stderr)
            return 1
    print(f"Uploaded: plugin {plugin_id}, version {version_id}. It appears once the QGIS team has approved it.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
