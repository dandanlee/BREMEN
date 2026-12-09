"""Public BREMEN identity shared by the Mac build and outbound integrations."""
import base64
from functools import lru_cache
from pathlib import Path

NAME = "BREMEN"
VERSION = "2.42.0"
BUILD = "122"
USER_AGENT = f"{NAME}/{VERSION}"
ASSETS = Path(__file__).resolve().parents[1] / "ui" / "brand"


@lru_cache(maxsize=4)
def icon_uri(size=64):
    """Self-contained public icon. No account, local URL or remote fetch."""
    data = (ASSETS / f"bremen-{size}.png").read_bytes()
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def client_info(name="bremen"):
    return dict(name=name, title=NAME, version=VERSION)


def mcp_info(protocol, name="bremen"):
    # Keep the old handshake shape for peers negotiating a pre-icons revision.
    info = dict(name=name, version=VERSION)
    if protocol >= "2025-11-25":
        info["title"] = NAME
        try:
            info["icons"] = [dict(src=icon_uri(), mimeType="image/png", sizes=["64x64"])]
        except OSError:
            pass  # An incomplete install must not prevent an existing tool connection.
    return info
