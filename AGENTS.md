# wtyq agent guide

Use this file as the command, escaping, connection, and file-transfer contract for code that uses `wtyq`.

## Non-negotiable rules

1. Pass executable names and arguments as separate values. Never build a shell command from application data.
2. Do not call `shlex.quote`, concatenate quoted strings, or add a second escaping helper. `wtyq` owns shell formulation.
3. Use command combinators for pipes, redirections, and text input. Do not replace them with `sh -c`.
4. Use `Chdir` for a working directory; do not write `cd` shell fragments.
5. When shell syntax is genuinely required, keep the script static and pass every dynamic value as a positional argument.
6. Use `SshConfig` for connection settings. `ssh_args` is only for OpenSSH options that have no typed field.
7. Use a bound context for working directories, `sudo`, containers, or sourced environments. Do not prefix every command manually.
8. Domain adapters own their executable details and secrets. Callers of `Mysql` must pass connection fields, not construct `mysql`, `mysqldump`, `env`, or `MYSQL_PWD` argv.
9. Keep `SshHost` and bound contexts inside `async with` so agents, sockets, and remote contexts are closed.

## Connections

```python
from wtyq import SshConfig, SshHost

async with SshHost(SshConfig("user@example.com", port=40022)) as host:
    result = await host["uname"]["-a"].run()
```

`SshHost("user@example.com")` is the short form when defaults and SSH config are sufficient. Agent bootstrap uses passwordless `sudo` by default; pass `SshConfig(..., agent_sudo=False)` for hosts that must run the agent as the SSH user.

```python
SshConfig(
    destination="user@example.com",
    port=40022,
    ssh_args=("-i", "/path/to/key"),
    timeout=30,
)
```

Do not put `-p` in `ssh_args`; use `port`. Do not add `-T`, `BatchMode`, reverse forwarding, or agent bootstrap options. `wtyq` owns those.

## Commands are argv, not shell strings

Preferred forms:

```python
result = await host.run("printf", "%s\n", value, check=True)
result = await host["printf"]["%s\n", value].run()
result = await host.cmd["printf"]["%s\n", value].run()
```

Spaces, quotes, dollar signs, newlines, globs, and semicolons inside `value` remain one literal argument.

Wrong:

```python
await host.shell(f"printf '%s\\n' {shlex.quote(value)}")
await host["sh"]["-c", f"printf '%s\\n' {value}"].run()
await host.run(f"printf '%s\\n' {value}")
```

The first two duplicate or bypass `wtyq` escaping. The third passes the whole string as an executable name; `run()` does not invoke a shell.

## Pipes, redirections, and input

Use operators; `wtyq` quotes every constituent command and target:

```python
pipeline = host["find"][root, "-type", "f"] | host["sort"]
result = await pipeline.run()

await (host["mysqldump"][database] > dump_path).run()
await (host["mysql"][database] < dump_path).run()
await (host["printf"]["%s\n", line] >> log_path).run()
await (host["program"] >= error_path).run()  # stderr redirection
```

Feed text with `<<`:

```python
result = await (host["bash"] << script_text).run()
```

`<<` is text input, rejects NUL, and is formulated safely by `wtyq`. Binary stdin is not currently supported; use the file API when bytes must remain bytes.

### Direct stager execution in a directory

Do not download or upload a fetched shell stager locally. Let remote `curl` stream it directly to `bash` inside a bound working-directory context:

```python
from wtyq import Chdir

async with host.context(Chdir(remote_path)) as target:
    result = await (target["curl"]["-L", script_url] | target["bash"]).run(check=False)
```

`remote_path` and `script_url` remain argv values. `wtyq` owns formulation of the wrapper and pipeline. Do not use process substitution, interpolate either value into shell source, or create a temporary stager file.

## When a shell is allowed

`host.shell()` is for fixed shell syntax that cannot be expressed by combinators. Application data must not be interpolated into its string.

```python
# Acceptable: fixed diagnostic command, no dynamic data.
await host.shell("set -o pipefail; producer | consumer", check=True)

# Preferred: bind the working directory, then execute argv.
async with host.context(Chdir(directory)) as work:
    await work[executable].run()
```


## Privilege and execution contexts

Bind wrappers once, then use normal argv commands:

```python
from wtyq import Chdir, LxcAttach, Source, Sudo

async with host.context(Chdir("/srv/app")) as app:
    await app["python3"]["worker.py"].run()

async with host.context(Sudo(user="www-data")) as www:
    await www["id"].run()

async with host.context(LxcAttach("app"), Source("/etc/profile")) as app:
    await app["python3"]["worker.py"].run()
```

Contexts preserve argv boundaries and run a persistent descendant agent. Both commands and `context.files` therefore observe the same working directory, user, container rootfs, and namespaces. Do not spell `cd`, `sudo`, `lxc-attach`, or `. profile && ...` at each callsite.

Descendant contexts require a target-compatible agent binary plus `sh`, `mktemp`, and `dd` with `iflag=fullblock` in an executable writable temporary directory. Their protocol owns standard input/output; contexts cannot provide a PTY.

## Files

Use `host.files`, not `cat`, base64, temporary shell scripts, SCP, or SFTP clients:

```python
file = host.files.file("/tmp/data.bin")
await file.write_bytes(payload)
assert await file.read_bytes() == payload
await host.files.remove(file.path)

entries = await host.files.directory("/srv/app").scandir()
await source.files.file(source_path).copy_to(destination.files.file(destination_path))
```

Use `try/finally` for temporary remote files. Prefer direct text input over a temporary file when the consumer reads stdin.

## Results, failures, and background work

`Command.run()` checks exit status by default. `RemoteContext.run()` does not, so pass `check=True` explicitly there.

```python
result = await host["program"].run()                 # raises on nonzero
result = await host["program"].run(check=False)      # inspect returncode/stderr
result = await host.run("program", check=True)
```

Use timeouts at the operation:

```python
result = await host["program"].run(timeout=30)
```

Use the provided modifiers rather than creating local subprocess tasks:

```python
from wtyq import background, check

result = await (host["program"] & check)
process = host["program"] & background
returncode = await process.wait()
```

## Domain adapters

Adapters hide command construction:

```python
from wtyq.mysql import Mysql

mysql = Mysql(
    host,
    database="app",
    host="db.internal",
    user="app",
    password=password,
)
await mysql.dump_sql("/tmp/app.sql")
rows = await mysql.query("SELECT name FROM users WHERE id = ?", user_id)
```

Do not recreate adapter internals at callsites. In particular, do not pass arbitrary executable fragments to an adapter and do not expose secret transport such as `MYSQL_PWD` outside the adapter.

## Review checklist

Before accepting wtyq consumer code, verify:

- No `subprocess`, Paramiko, Fabric, direct `ssh`, SCP, or SFTP duplicates a wtyq capability.
- No `shlex.quote` or home-grown escaping exists in consumer code.
- Dynamic values are argv entries or `$1`/`$2` values to a fixed shell script.
- Pipes, redirects, and text input use `|`, `>`, `>>`, `>=`, `<`, and `<<`.
- Connection port uses `SshConfig.port`.
- Working directories and privilege use `host.context(Chdir(...), Sudo(...))`.
- Files use `host.files`.
- Domain callers use domain fields, not command fragments.
- Hosts and contexts are closed with `async with`.
- The real remote path is exercised end to end after behavior changes.
