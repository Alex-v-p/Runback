# Changelog

User-visible changes to Runback.

## Unreleased

- The app starts with Docker Compose as a demo with a synthetic library. Recordings are mounted read-only, and a demo and a real library can never share a database. The app refuses to start when its mode does not match the mounted recordings, or when the demo library differs from the one its database was started with.
