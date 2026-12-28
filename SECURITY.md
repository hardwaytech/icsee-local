# Security Policy

## Supported Versions

Security fixes go into the latest release. If you are on an older
version, update first: the problem may already be fixed.

## Reporting a Vulnerability

Please report it privately, through
[a new security advisory](https://github.com/hardwaytech/icsee-local/security/advisories/new),
and not as a public issue. This gives the maintainers a chance to fix
the problem before it is public.

What helps:

- what an attacker needs (to be on the same network, to be a Home
  Assistant user, to run a program on the same machine);
- what they gain;
- the version of ICSee Local and of Home Assistant, and the camera's
  model and firmware.

Please leave out your cameras' serial numbers and passwords, and any
public address of yours.

## What to expect of the integration

What the integration exposes and what it does not protect against is
described in [HOW_IT_WORKS.md](HOW_IT_WORKS.md#security-model). In
short:

- it opens no port on your network and makes no connection to the
  internet, unless you turn on waking a camera: then it listens on TCP
  port 6612, and passes on what the camera and its maker's server say
  to each other;
- it does not encrypt what the cameras send, because the cameras do
  not, and that includes a login that can be recorded and used again;
- it stores each camera's password the way Home Assistant stores every
  integration's credentials.

A weakness in the cameras' own firmware or in the maker's service is
outside what this project can fix.
