"""Local mode accepts loopback clients only (ADR-0032); Starlette's test client otherwise reports "testclient"."""

LOOPBACK = ("127.0.0.1", 50000)
