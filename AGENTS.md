# Instructions for contributors and autonomous agents

## Development environment

- This project is a Home Assistant custom integration. The source
  languages are Python, JSON and YAML.
- The integration has no requirements beyond Home Assistant itself. Do
  not add one without a strong reason: the protocol and the video
  server are plain `asyncio`.
- Package management for development uses `uv`. Use `uv run ...` to
  run commands on the project.

## Layout

- `custom_components/icsee_local/` is the integration, and everything
  that is installed. `dvrip.py`, `watcher.py`, `video.py`, `rtsp.py`
  and `heartbeat.py` must not import Home Assistant: they are tested
  with Python alone.
- `custom_components/icsee_local/translations/en.json` holds every
  text a dialog shows.
- `custom_components/icsee_local/brand/` holds the icon. `draw.py`
  there draws it; it is not part of the running integration.
- `tests/protocol/` tests the five modules above with `unittest` and
  nothing else. `tests/test_*.py` test the rest inside Home Assistant.
- `tests/fake_camera.py` is the stand-in camera every test talks to.
  What a real camera is found to do differently goes into it first, so
  that a test fails before the code is changed.
- The documentation is the Markdown at the top level.

## Rules that are not negotiable

- **No real identifiers, anywhere.** No real serial number, MAC
  address, password, address or host name in code, tests, docs,
  commit messages, issues or pull requests. Use serials that are
  plainly made up (`0a00test00cam01`), MAC addresses from
  `00:00:5E:00:53:xx`, and addresses from `192.0.2.0/24`,
  `198.51.100.0/24` or `203.0.113.0/24`. A recording of a real
  camera's traffic holds all of them: never commit one.
- **No test reaches a real camera or leaves the machine.**
- **One login per wake-up, and never again after a refusal.** A camera
  locks its account after a few wrong logins in a row. Nothing may
  retry a login the camera refused, and no change may add a path that
  does.
- **Nothing is written to a camera.** A change that writes a setting
  needs a discussion first.
- **Every second awake costs battery.** A connection is closed as soon
  as it has done its work, and nothing holds one without a limit.
- **The password is in no state, attribute, address or log line.**
- **Never send a camera a request to see what happens** in code that
  ships.
- **Local only.** The integration talks to the cameras and to nothing
  else: no account, no server of the maker. The one exception is off
  unless the user turns it on: `heartbeat.py` passes on, unchanged, what
  a camera and its maker's server say to each other, so that the app
  still wakes a camera whose connection comes to Home Assistant. It
  sends that server nothing of its own.
- **Everything works without waking.** It needs a rule in the user's
  router, which not everybody can make. No other part may depend on it.
- **No code for a router.** How to make the rule is in the README, in
  words that fit any router. The integration controls none.
- **No code from projects under another licence.** This one is MIT.
  Some of the public work on this protocol is AGPL: read it for facts,
  and write the code anew.

## Coding standards

- Python is checked with `uv run ruff check .` and
  `uv run ruff check --select I .` for the order of imports.
- The code is formatted by hand, with lines up to 120 characters and
  comments that say why. It is not run through a formatter.
- A text a user sees says what happened and what to do next, in plain
  words.

## Testing instructions

```sh
python3 -m unittest discover -s tests/protocol -t .
uv run pytest
```

- A change in behaviour comes with a test that fails without it.
- A new camera model that was tried on real hardware is added to
  `DEVICES.md` with its firmware and with what was tried. What was not
  tried is said too.

## Documentation

- Document what the code does, and say "untested" where it is.
- A change to an entity or a dialog changes `README.md` or
  `ENTITIES.md` in the same pull request.

## Releases

- The version is `version` in
  `custom_components/icsee_local/manifest.json`. A release is a GitHub
  release whose tag is that same version.
- `hacs.json` names the oldest Home Assistant version the integration
  is tested with.
