from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SshConfig:
    destination: str
    port: int | None = None
    fallback_ports: tuple[int, ...] = ()
    ssh_args: tuple[str, ...] = ()
    agent_path: Path | None = None
    agent_sudo: bool = True
    timeout: float = 30.0


@dataclass(frozen=True, slots=True)
class SftpConfig:
    host: str
    username: str
    password: str
    port: int = 22
    timeout: float = 30.0
    max_connections: int = 4


@dataclass(frozen=True, slots=True)
class FtpConfig:
    host: str
    username: str = "anonymous"
    password: str = ""
    port: int = 21
    tls: bool = False
    timeout: float = 30.0
    max_connections: int = 4
