# Acknowledgements

ICSee Local stands on the work of others.

## Projects

- **[Imou Local](https://github.com/hardwaytech/imou-local)**, our own
  integration for another make of camera. This one has its structure.
- **[make-all/tuya-local](https://github.com/make-all/tuya-local)**,
  whose layout and documentation Imou Local follows, and so this
  project too.
- **[Home Assistant](https://www.home-assistant.io/)** and everyone
  who builds it.
- **[dbuezas/icsee-ptz](https://github.com/dbuezas/icsee-ptz)**, the
  Home Assistant integration for iCSee cameras that are always on. If
  yours has a power supply, that is the one to look at.

## The cameras' protocol

What this integration uses of the protocol was checked against a real
camera. Two public sources helped to know what to look for:

- the maker's own
  [demo app](https://github.com/jlinklab/jlink-funsdk-android-demo),
  which explains the battery report;
- **[dimerr/xmdms](https://github.com/dimerr/xmdms)**, a thorough study
  of the protocol. It was read for facts; none of its code is here.

The protocol is not documented by the maker for this use, and may
change with a firmware update.

## Trademarks

"iCSee" and "XiongMai" belong to their owners. This project is not
affiliated with, endorsed by or supported by them.

The icon was drawn for this project, after the look of the iCSee app's
own. None of the app's artwork is in it.

## Contributors

Reports of how other camera models behave, and pull requests, are
credited here as they come in.
