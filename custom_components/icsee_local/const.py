"""Names and numbers the files of this integration share."""

DOMAIN = "icsee_local"
SIGNAL = "icsee_local_changed_{}"     # dispatched, per camera key, when what is known of the camera changed
SIGNAL_MOTION = "icsee_local_motion_{}"    # dispatched, per camera key, when something moved

# An entry's data. The serial number is the one the camera gave when it was added.
CONF_HOST = "host"
CONF_USER = "user"
CONF_PASSWORD = "password"
CONF_SERIAL = "serial"
CONF_MAKER = "maker"              # the server of the maker the camera last talked to while it slept

# An entry's options.
OPTION_WAKE = "wake"              # wake the camera from Home Assistant: heartbeat.py

DEFAULT_USER = "admin"

# The motion sensor stays on this long after the last motion. The camera wakes at a motion and then
# goes back to sleep: it never says that the motion ended.
MOTION_LASTS = 60.0


def camera_key(entry) -> str:
    """What a camera is known by for as long as its entry lives: its device's identifier and the
    start of its entities' unique ids. It is the entry's own id. The serial would not do: a
    camera can be replaced."""
    return entry.entry_id
