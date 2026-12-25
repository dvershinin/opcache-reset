# Local WordPress + OPcache testbed

This docker setup spins up:
- MariaDB
- WordPress (Apache, PHP 8.2 with OPcache enabled)
- WP-CLI
- PHP-FPM pools, reached over FastCGI (no published ports):
  - `php-fpm` - unix socket, memory only
  - `php-fpm-file-cache` - TCP 9000, memory plus a file cache of its own
  - `php-fpm-file-only` - TCP 9000, `opcache.file_cache_only=1`, cannot write the parent of its cache directory
  - `php-fpm-root` - TCP 9000, a root worker on a cache directory owned by `www-data`
  - `php-fpm-quoted-off` - TCP 9000, `php_admin_value[opcache.file_cache_only] = "off"`
  - `php-fpm-no-rename` - TCP 9000, `rename` and `unlink` in `disable_functions`
  - `php-fpm-upgrade` - TCP 9000, caches the plugin itself, which a test updates from 2.4.3 to the checkout
- Python pytest tester

The plugin in this repo is mounted into the WordPress container at `wp-content/plugins/opcache-reset`.

## Prereqs
- Docker and Docker Compose

## Usage

```bash
make up         # start services
make setup      # install WP, enable permalinks, activate plugin
make tests      # run pytest suite
make pytest     # run pytest directly
make logs       # follow logs
make down       # stop and remove containers
make clean      # also remove volumes
```

If port 8080 is in use, specify a different port:

```bash
TEST_PORT=8888 make up
TEST_PORT=8888 make setup
TEST_PORT=8888 make tests
```

## Notes
- OPcache is configured with file cache at `/tmp/opcache` for testing file cache clearing.
- The PHP-FPM services verify the plugin's direct FastCGI reset path, including clearing a file cache that only the pool knows about.
- The TCP pools do not cache the plugin directory, so an edited reset handler works without restarting them. The exception is `php-fpm-upgrade`: a real pool does cache it, and an update has to reach it nevertheless. Its plugin directory is not the checkout but a directory in the `wp_data` volume that the tests fill, first with the static copy of 2.4.3 in `tests/fixtures/opcache-reset-2.4.3/`.
- A reset removes only OPcache's own entries. `tests/fixtures/cache-directory.php` plants files and look-alikes that have to survive it; a fixture that stands for a cache file needs the `OPCACHE\0` header.
- `/tmp/wp-cli-opcache` in the `wordpress` container is the directory that `GPS_OPCACHE_RESET_EXTRA_FILE_CACHE` names. `wordpress-no-shell` does not define the constant.
- The plugin hooks into `upgrader_process_complete` to reset OPcache after WordPress updates.

## Tests

The `tester` service runs Python `pytest` inside Docker and relies on an MU plugin providing REST control endpoints.

Run tests:

```bash
make tests
```

Notes:
- Tests live under `tests/`.
- `tests/mu-plugins/test-control.php` exposes REST endpoints:
  - `GET /wp-json/test/v1/opcache-status` - Get OPcache status
  - `POST /wp-json/test/v1/opcache-reset` - Trigger OPcache reset
  - `POST /wp-json/test/v1/simulate-update` - Simulate plugin update (fires `upgrader_process_complete`)
  - `GET /wp-json/test/v1/file-cache-info` - Get file cache directory info
  - `POST /wp-json/test/v1/post` - Create a test post

For isolated local runs, you can use `tests/docker-compose.yml` and `tests/setup.sh`:

```bash
cd tests
export TEST_PORT=8888  # if 8080 is in use
docker compose up -d db wordpress  # not a bare `up`, which also starts the tester
bash setup.sh
docker compose run --rm tester -q
docker compose down -v
```
