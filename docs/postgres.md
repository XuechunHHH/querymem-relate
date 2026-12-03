# Postgres to DuckDB (optional)

```bash
uv sync --extra postgres
uv run querymem check "SELECT name, round(price) FROM products ORDER BY name" --from postgres --setup examples/products.pg.sql
```

`PG-R-ROUND-FLOAT` rewrites `round()` on the float `price` column to `round_even()`, because Postgres rounds float ties half to even on common platforms. It leaves `round()` on numeric values alone, since numeric already rounds like DuckDB. The verdict is still `mismatch`: `PG-T-COLLATION` explains why. Postgres sorts `_sample, apple, Banana, cherry` (en_US), and DuckDB sorts `Banana, _sample, apple, cherry` (bytes).

No Docker. The extra installs [pgserver](https://github.com/orm011/pgserver), which ships PostgreSQL 16.2 binaries.

- **Where it runs.** The first Postgres check in a process starts a private server in a temp directory. It listens on a Unix socket in a 0700 directory, with no TCP port. The server and its directory are deleted at exit, including on SIGTERM, SIGHUP, and Ctrl-C. SIGKILL cannot be caught and leaves them behind.
- **Locale.** Checks run in a database created with the `en_US.UTF-8` locale, so the machine needs that locale. If it is missing, `check` returns `ENGINE_START_FAILED` with the fix.
- **Privileges.** Checked SQL is untrusted. On Postgres, each check gets a fresh non-superuser role with no CREATE on the database, and a schema that the server's admin creates for that role. Both are dropped after the check, with anything the role owns. So a setting from `ALTER ROLE ... SET` or a password does not reach the next check, and a check running at the same time cannot read the schema. A superuser could run shell commands with `COPY ... TO PROGRAM`. SQLite cannot `ATTACH` files. DuckDB has external access off, a 2 GB memory limit, and 4 threads. Its spill, secret, and extension directories are one private temp directory, with spill capped at 1 GB, removed after the check.
- **Windows.** querymem refuses to start pgserver there (`ENGINE_START_FAILED`). pgserver would listen on 127.0.0.1 with trust auth, so any local process could connect as its superuser. Use macOS or Linux, for example WSL.
- **Root.** pgserver changes the host when run as root (it adds a system user and opens directory permissions), so querymem refuses to start it as root. Use a normal user.

Without the extra, `check --from postgres` returns `ENGINE_UNAVAILABLE` with the install command.

To re-verify all knowledge and rebuild the store, install every extra first:

```bash
uv sync --extra postgres
uv run querymem seed
```

`seed` writes to a temp file and replaces `data/querymem.rl` only when every pair seeded. If an engine is missing or fails to start, it returns `SEED_INCOMPLETE` and leaves the store as it was. Pass `--allow-partial` to seed only the pairs that work.

Known limits of pgserver:

- Its last release was June 2024, so Postgres is frozen at 16.2 and misses later 16.x security fixes. The isolation of checked SQL relies on that server's privilege checks. That is acceptable for a disposable local checker.
- Wheels exist for Python 3.12 and earlier on macOS, Linux x86_64, and Windows. There is no Linux aarch64 wheel, so the Postgres pair does not run there, and `check --from postgres` returns `ENGINE_UNAVAILABLE`.
- Rows stream one at a time, but the driver still receives each row whole. One Postgres value can be up to 1 GB before the byte cap sees it.
- Ctrl-C while the server is still starting can leave its temp directory behind.
