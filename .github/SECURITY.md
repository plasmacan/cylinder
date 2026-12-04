# Security policy

## Reporting a vulnerability

Please report a security problem in Cylinder privately, and not in a public issue or pull request. Use
[Report a vulnerability](https://github.com/plasmacan/cylinder/security/advisories/new). What you write
there is seen only by you and the maintainers.

Say what you found, how to reproduce it, and which version of Cylinder you saw it in.

## Supported versions

A security problem is fixed in a new release, and not in older ones. From 1.0, a release with the same
major number as yours needs no change to an app that uses what the
[reference](https://plasmacan.github.io/cylinder/reference/#what-is-promised) promises, so upgrade to the
newest one to get the fix. A release that needs a newer Python or Werkzeug, or allows a newer Werkzeug,
says so in its changelog.

## Securing an app built on Cylinder

To secure an app of your own, see the [security checklist](https://plasmacan.github.io/cylinder/security/)
in the documentation. It covers what to check before an app faces the internet.
